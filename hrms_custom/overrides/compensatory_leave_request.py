from datetime import timedelta
import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, format_date, get_datetime, get_url_to_list, getdate, nowdate
from hrms.hr.doctype.compensatory_leave_request.compensatory_leave_request import CompensatoryLeaveRequest
from hrms.hr.utils import (
    create_additional_leave_ledger_entry,
    get_holiday_list_for_employee,
    get_leave_period,
    validate_active_employee,
    validate_dates,
)
from hrms_custom.hrms_custom.utils.attendance_lock import check_compensatory_leave_request_lock
from hrms_custom.hrms_custom.utils.attendance_request_guard import (
    has_full_day_request,
    has_full_day_request_for_date,
)


def validate_self_approval(doc, method=None):
    if not doc.employee:
        return
    employee_user = frappe.db.get_value("Employee", doc.employee, "user_id")
    if employee_user == frappe.session.user and frappe.session.user != "Administrator":
        frappe.throw(_("Self-approval for Compensatory Leave Requests is not allowed"), frappe.PermissionError)


def check_approved_comp_off_before_attendance_cancel(doc, method=None):
    """Block cancelling Attendance if an approved Compensatory Leave Request covers that date."""
    if not doc.employee or not doc.attendance_date:
        return
    approved = frappe.get_all(
        "Compensatory Leave Request",
        filters={
            "employee": doc.employee,
            "docstatus": 1,
            "work_from_date": ["<=", doc.attendance_date],
            "work_end_date": [">=", doc.attendance_date],
        },
        pluck="name",
        limit=5,
    )
    if approved:
        frappe.throw(
            _(
                "Cannot cancel Attendance {0} because approved Compensatory Leave Request(s) {1} cover {2}. "
                "Please cancel the Compensatory Leave Request first."
            ).format(frappe.bold(doc.name), ", ".join(approved), format_date(doc.attendance_date)),
            frappe.ValidationError,
        )


def _get_approver_user(employee):
    emp = frappe.db.get_value("Employee", employee, ["leave_approver", "reports_to"], as_dict=True)
    if not emp:
        return None
    if emp.leave_approver:
        return emp.leave_approver
    if emp.reports_to:
        return frappe.db.get_value("Employee", emp.reports_to, "user_id")
    return None


def _send_compoff_notification(to_user, subject, message, ref_name, from_user=None):
    if not to_user:
        return
    try:
        pwa = frappe.get_doc({
            "doctype": "PWA Notification",
            "to_user": to_user,
            "from_user": from_user or frappe.session.user,
            "message": message,
            "read": 0,
            "reference_document_type": "Compensatory Leave Request",
            "reference_document_name": ref_name,
        })
        pwa.insert(ignore_permissions=True)
    except Exception:
        frappe.log_error(title="Comp-Off PWA Notification Failed", message=frappe.get_traceback())

    try:
        frappe.sendmail(
            recipients=[to_user],
            subject=subject,
            message=message,
            reference_doctype="Compensatory Leave Request",
            reference_name=ref_name,
        )
    except Exception:
        # Never fail workflow due to local/dev SMTP configuration
        pass


class CustomCompensatoryLeaveRequest(CompensatoryLeaveRequest):
    def validate(self):
        if self.flags.get("allow_status_update") and self.custom_status in ("Rejected", "Cancelled"):
            if self.is_new():
                frappe.throw(_("Cannot reject or cancel an unsaved Compensatory Leave Request."), frappe.ValidationError)
            for df in self.meta.fields:
                if df.fieldname and df.fieldname not in ("custom_status", "custom_rejection_reason") and df.fieldtype not in (
                    "Section Break",
                    "Column Break",
                    "Tab Break",
                    "HTML",
                    "Button",
                ):
                    if self.has_value_changed(df.fieldname):
                        frappe.throw(
                            _("Cannot modify field {0} during status update.").format(df.label or df.fieldname),
                            frappe.ValidationError,
                        )
            return

        if not self.flags.get("allow_status_update") and not self.is_new():
            prev_status = frappe.db.get_value("Compensatory Leave Request", self.name, "custom_status")
            if prev_status in ("Rejected", "Cancelled"):
                frappe.throw(
                    _("Cannot modify a {0} Compensatory Leave Request. Please create a new request.").format(prev_status),
                    frappe.ValidationError,
                )

        validate_active_employee(self.employee)
        validate_dates(self, self.work_from_date, self.work_end_date)
        if getdate(self.work_end_date) > getdate(nowdate()):
            frappe.throw(_("Cannot apply Compensatory Leave Request for future dates."), frappe.ValidationError)

        check_compensatory_leave_request_lock(self)

        if self.half_day:
            if not self.half_day_date:
                frappe.throw(_("Half Day Date is mandatory"))
            if not getdate(self.work_from_date) <= getdate(self.half_day_date) <= getdate(self.work_end_date):
                frappe.throw(_("Half Day Date should be in between Work From Date and Work End Date"))

        if not self.custom_status:
            self.custom_status = "Pending Approval"

        self.validate_overlap()
        self.validate_holidays()
        self.validate_attendance()
        if not self.leave_type:
            frappe.throw(_("Leave Type is mandatory"))

    def after_insert(self):
        approver = _get_approver_user(self.employee)
        if approver:
            emp_name = self.employee_name or frappe.db.get_value("Employee", self.employee, "employee_name") or self.employee
            msg = _("{0} requested Comp-Off Credit for {1} to {2}.").format(
                emp_name, format_date(self.work_from_date), format_date(self.work_end_date)
            )
            _send_compoff_notification(
                to_user=approver,
                subject=_("New Comp-Off Credit Request: {0}").format(emp_name),
                message=msg,
                ref_name=self.name,
            )

    def validate_overlap(self):
        overlapping = frappe.db.sql(
            """
            SELECT name
            FROM `tabCompensatory Leave Request`
            WHERE employee = %s
              AND name != %s
              AND work_from_date <= %s
              AND work_end_date >= %s
              AND (
                  docstatus = 1
                  OR (docstatus = 0 AND COALESCE(custom_status, 'Pending Approval') NOT IN ('Rejected', 'Cancelled'))
              )
            LIMIT 1
            """,
            (self.employee, self.name or "", self.work_end_date, self.work_from_date),
            as_dict=True,
        )
        if overlapping:
            frappe.throw(
                _("Compensatory Leave Request {0} already exists for these dates.").format(overlapping[0].name),
                frappe.ValidationError,
            )

    def _resolve_shift_for_date(self, d):
        sa = frappe.get_all(
            "Shift Assignment",
            filters={"employee": self.employee, "docstatus": 1, "start_date": ["<=", d]},
            fields=["shift_type", "end_date"],
            order_by="start_date desc",
            limit=5,
        )
        for row in sa:
            if not row.end_date or getdate(row.end_date) >= d:
                return row.shift_type
        return frappe.db.get_value("Employee", self.employee, "default_shift")

    def _is_optional_holiday_list(self, hl_name, company):
        if not hl_name:
            return False
        if frappe.db.has_column("Holiday List", "custom_is_optional") and cint(frappe.db.get_value("Holiday List", hl_name, "custom_is_optional")):
            return True
        return bool(frappe.db.exists("Leave Period", {"company": company, "optional_holiday_list": hl_name}))

    def _is_valid_holiday_for_date(self, d, shift_name=None):
        company = frappe.db.get_value("Employee", self.employee, "company")
        hl = None
        if shift_name:
            hl = frappe.db.get_value("Shift Type", shift_name, "holiday_list")
        if not hl:
            try:
                hl = get_holiday_list_for_employee(self.employee, raise_exception=False, as_on=d)
            except TypeError:
                hl = get_holiday_list_for_employee(self.employee, raise_exception=False)
        if not hl and company:
            hl = frappe.db.get_value("Company", company, "default_holiday_list")
        if not hl or self._is_optional_holiday_list(hl, company):
            return False
        return bool(frappe.db.exists("Holiday", {"parent": hl, "holiday_date": d}))

    def validate_holidays(self):
        curr = getdate(self.work_from_date)
        end = getdate(self.work_end_date)
        invalid_dates = []
        while curr <= end:
            shift_name = self._resolve_shift_for_date(curr)
            if not self._is_valid_holiday_for_date(curr, shift_name=shift_name):
                invalid_dates.append(format_date(curr))
            curr = add_days(curr, 1)
        if invalid_dates:
            frappe.throw(
                _("{0} is not a valid Weekly Off or Mandatory Holiday (Optional Holidays are excluded).").format(
                    ", ".join(frappe.bold(x) for x in invalid_dates)
                ),
                frappe.ValidationError,
            )

    def _get_shift_thresholds(self, shift_name):
        if not shift_name:
            return 8.0, 4.0
        st = frappe.db.get_value(
            "Shift Type",
            shift_name,
            ["working_hours_threshold_for_half_day", "working_hours_threshold_for_absent"],
            as_dict=True,
        )
        if not st:
            return 8.0, 4.0
        full_t = flt(st.working_hours_threshold_for_half_day) or 8.0
        half_t = flt(st.working_hours_threshold_for_absent) or 4.0
        return full_t, half_t

    def _get_real_punch_summary(self, d):
        d_obj = getdate(d)
        d_str = str(d_obj)
        shift_name = self._resolve_shift_for_date(d_obj)
        st = None
        if shift_name:
            st = frappe.db.get_value(
                "Shift Type",
                shift_name,
                ["name", "start_time", "end_time", "begin_check_in_before_shift_start_time", "allow_check_out_after_shift_end_time"],
                as_dict=True,
            )

        day_start_dt = get_datetime(f"{d_str} 00:00:00")
        day_end_dt = get_datetime(f"{d_str} 23:59:59")
        is_night = False
        if st and st.start_time is not None and st.end_time is not None:
            start_dt = get_datetime(f"{d_str} {st.start_time}")
            end_dt = get_datetime(f"{d_str} {st.end_time}")
            is_night = end_dt <= start_dt
            if is_night:
                end_dt += timedelta(days=1)
            win_start = start_dt - timedelta(minutes=cint(st.begin_check_in_before_shift_start_time))
            win_end = end_dt + timedelta(minutes=cint(st.allow_check_out_after_shift_end_time))
            q_start = win_start if is_night else min(win_start, day_start_dt)
            q_end = max(win_end, day_end_dt)
        else:
            win_end = day_end_dt
            q_start = day_start_dt
            q_end = day_end_dt

        logs_by_name = {}
        for l in frappe.get_all(
            "Employee Checkin",
            filters={
                "employee": self.employee,
                "shift_start": ["between", [f"{d_str} 00:00:00", f"{d_str} 23:59:59"]],
            },
            fields=["name", "log_type", "time", "custom_auto_closed", "shift", "shift_start"],
            order_by="time asc",
        ):
            logs_by_name[l.name] = l

        for l in frappe.get_all(
            "Employee Checkin",
            filters={
                "employee": self.employee,
                "time": ["between", [q_start, q_end]],
            },
            fields=["name", "log_type", "time", "custom_auto_closed", "shift", "shift_start"],
            order_by="time asc",
        ):
            if l.name in logs_by_name:
                continue
            if l.shift_start and getdate(l.shift_start) != d_obj:
                continue
            if is_night and not l.shift_start and l.log_type == "OUT" and l.time and getdate(l.time) == d_obj and l.time.hour < 12:
                continue
            if l.time and getdate(l.time) > d_obj:
                if l.log_type != "OUT" or l.time > win_end:
                    continue
                if l.shift and st and l.shift != st.name:
                    continue
            logs_by_name[l.name] = l

        logs = sorted(logs_by_name.values(), key=lambda x: x.time)
        ins = [l for l in logs if l.log_type == "IN"]
        if not ins:
            return None
        first_in = ins[0]
        outs = [
            l for l in logs
            if l.log_type == "OUT"
            and not cint(l.custom_auto_closed)
            and (l.time - first_in.time).total_seconds() >= 60
        ]
        if not outs:
            return None
        last_out = outs[-1]
        hrs = round((last_out.time - first_in.time).total_seconds() / 3600.0, 2)
        return {
            "hours": hrs,
            "in_time": first_in.time,
            "out_time": last_out.time,
            "shift": first_in.shift,
            "log_names": [l.name for l in logs],
        }

    def _has_ar_for_date(self, d, include_pending=False):
        docstatuses = [0, 1] if include_pending else [1]
        rows = frappe.get_all(
            "Attendance Request",
            filters={
                "employee": self.employee,
                "docstatus": ["in", docstatuses],
                "reason": ["in", ["Regularization", "On Duty"]],
                "from_date": ["<=", d],
                "to_date": [">=", d],
            },
            fields=["name", "docstatus", "workflow_state"],
        )
        for r in rows:
            if r.docstatus == 0 and (r.workflow_state or "").strip() in ("Rejected", "Cancelled"):
                continue
            return True
        return False

    def validate_attendance(self):
        curr = getdate(self.work_from_date)
        end = getdate(self.work_end_date)
        while curr <= end:
            shift_name = self._resolve_shift_for_date(curr)
            full_t, half_t = self._get_shift_thresholds(shift_name)

            att = frappe.db.get_value(
                "Attendance",
                {"employee": self.employee, "attendance_date": curr, "docstatus": 1},
                ["name", "status", "working_hours", "custom_absent_due_to_missing_checkout", "shift"],
                as_dict=True,
            )
            if att:
                if att.shift:
                    full_t, half_t = self._get_shift_thresholds(att.shift)
                if att.status == "Work From Home":
                    frappe.throw(
                        _("Compensatory Leave cannot be claimed for Work From Home on {0}.").format(format_date(curr)),
                        frappe.ValidationError,
                    )
                if cint(att.custom_absent_due_to_missing_checkout) and not (
                    has_full_day_request(att.name)
                    or has_full_day_request_for_date(self.employee, curr)
                ):
                    frappe.throw(
                        _("Cannot claim Comp-Off on {0} due to Missing Check-out. Please regularize first.").format(format_date(curr)),
                        frappe.ValidationError,
                    )
                if att.status == "Absent":
                    frappe.throw(
                        _("You were marked Absent on {0}. Cannot claim Comp-Off.").format(format_date(curr)),
                        frappe.ValidationError,
                    )
                if flt(att.working_hours) < half_t and not self._has_ar_for_date(curr, include_pending=False):
                    frappe.throw(
                        _("Worked hours ({0}h) on {1} are below the minimum {2}h threshold.").format(
                            flt(att.working_hours), format_date(curr), half_t
                        ),
                        frappe.ValidationError,
                    )
                if att.status == "Half Day" and (not self.half_day or getdate(self.half_day_date) != curr):
                    frappe.throw(
                        _("You were only present for Half Day on {0}. Please mark Half Day for this date.").format(format_date(curr)),
                        frappe.ValidationError,
                    )
            else:
                punch = self._get_real_punch_summary(curr)
                has_ar = self._has_ar_for_date(curr, include_pending=True)
                if punch:
                    if punch["hours"] < half_t and not has_ar:
                        frappe.throw(
                            _("Worked hours ({0}h) on {1} are below the minimum {2}h threshold.").format(
                                punch["hours"], format_date(curr), half_t
                            ),
                            frappe.ValidationError,
                        )
                    if punch["hours"] < full_t and not has_ar and (not self.half_day or getdate(self.half_day_date) != curr):
                        frappe.throw(
                            _("You only worked {0}h on {1} (Half Day). Please mark Half Day for this date.").format(
                                punch["hours"], format_date(curr)
                            ),
                            frappe.ValidationError,
                        )
                elif not has_ar:
                    frappe.throw(
                        _("No valid check-in/out punches or Attendance found for {0}.").format(format_date(curr)),
                        frappe.ValidationError,
                    )
            curr = add_days(curr, 1)

    def before_submit(self):
        validate_self_approval(self)
        # Ensure submitted Attendance exists for each worked date (e.g. same-day punch approval before nightly job)
        curr = getdate(self.work_from_date)
        end = getdate(self.work_end_date)
        company = frappe.db.get_value("Employee", self.employee, "company")
        while curr <= end:
            if not frappe.db.exists("Attendance", {"employee": self.employee, "attendance_date": curr, "docstatus": 1}):
                punch = self._get_real_punch_summary(curr)
                shift_name = (punch["shift"] if punch and punch.get("shift") else None) or self._resolve_shift_for_date(curr)
                full_t, half_t = self._get_shift_thresholds(shift_name)
                if punch and punch["hours"] >= half_t:
                    att_status = "Present" if punch["hours"] >= full_t else "Half Day"
                    att_doc = frappe.get_doc({
                        "doctype": "Attendance",
                        "employee": self.employee,
                        "company": company,
                        "attendance_date": curr,
                        "status": att_status,
                        "shift": shift_name,
                        "working_hours": punch["hours"],
                        "in_time": punch["in_time"],
                        "out_time": punch["out_time"],
                    })
                    att_doc.flags.ignore_validate = True
                    att_doc.insert(ignore_permissions=True)
                    att_doc.submit()
                    if punch.get("log_names"):
                        frappe.db.sql(
                            """
                            UPDATE `tabEmployee Checkin`
                            SET attendance = %s
                            WHERE name IN %s AND (attendance IS NULL OR attendance = '')
                            """,
                            (att_doc.name, tuple(punch["log_names"])),
                        )
                elif not self._has_ar_for_date(curr, include_pending=False):
                    frappe.throw(
                        _("Cannot approve Comp-Off for {0}: no submitted Attendance or verified punches found.").format(format_date(curr)),
                        frappe.ValidationError,
                    )
            curr = add_days(curr, 1)

    def on_submit(self):
        frappe.db.sql("SELECT name FROM `tabEmployee` WHERE name = %s FOR UPDATE", (self.employee,))
        company = frappe.db.get_value("Employee", self.employee, "company")
        date_difference = date_diff(self.work_end_date, self.work_from_date) + 1
        if self.half_day:
            date_difference -= 0.5

        comp_leave_valid_from = add_days(self.work_end_date, 1)
        leave_period = get_leave_period(comp_leave_valid_from, comp_leave_valid_from, company)
        if not leave_period:
            comp_leave_valid_from_fmt = frappe.bold(format_date(comp_leave_valid_from))
            msg = _("This compensatory leave will be applicable from {0}.").format(comp_leave_valid_from_fmt)
            msg += " " + _(
                "Currently, there is no {0} leave period for this date to create/update leave allocation."
            ).format(frappe.bold(_("active")))
            frappe.throw(msg, title=_("No Leave Period Found"))

        lp = leave_period[0]
        if getdate(comp_leave_valid_from) > getdate(lp.to_date):
            frappe.throw(
                _("Compensatory leave validity start date {0} falls after the active Leave Period end date {1}.").format(
                    format_date(comp_leave_valid_from), format_date(lp.to_date)
                ),
                frappe.ValidationError,
            )

        leave_allocation = self._get_period_allocation(lp)
        if leave_allocation:
            if getdate(comp_leave_valid_from) < getdate(leave_allocation.from_date):
                leave_allocation.db_set("from_date", comp_leave_valid_from)
                leave_allocation.from_date = comp_leave_valid_from
            leave_allocation.new_leaves_allocated = flt(leave_allocation.new_leaves_allocated) + date_difference
            leave_allocation.validate()
            leave_allocation.db_set("new_leaves_allocated", leave_allocation.new_leaves_allocated)
            leave_allocation.db_set("total_leaves_allocated", leave_allocation.total_leaves_allocated)
            create_additional_leave_ledger_entry(leave_allocation, date_difference, comp_leave_valid_from)
        else:
            alloc_from = getdate(comp_leave_valid_from)
            is_carry_forward = frappe.db.get_value("Leave Type", self.leave_type, "is_carry_forward")
            allocation = frappe.get_doc({
                "doctype": "Leave Allocation",
                "employee": self.employee,
                "employee_name": self.employee_name,
                "leave_type": self.leave_type,
                "from_date": alloc_from,
                "to_date": lp.to_date,
                "carry_forward": cint(is_carry_forward),
                "new_leaves_allocated": date_difference,
                "total_leaves_allocated": date_difference,
                "description": self.reason,
            })
            allocation.insert(ignore_permissions=True)
            allocation.submit()
            leave_allocation = allocation

        self.db_set("leave_allocation", leave_allocation.name)
        self.db_set("custom_status", "Approved")

        emp_user = frappe.db.get_value("Employee", self.employee, "user_id")
        if emp_user:
            _send_compoff_notification(
                to_user=emp_user,
                subject=_("Comp-Off Credit Request Approved"),
                message=_("Your Comp-Off Credit Request for {0} to {1} has been approved.").format(
                    format_date(self.work_from_date), format_date(self.work_end_date)
                ),
                ref_name=self.name,
            )

    def _get_period_allocation(self, lp):
        rows = frappe.db.sql(
            """
            SELECT name
            FROM `tabLeave Allocation`
            WHERE employee = %s
              AND leave_type = %s
              AND from_date <= %s
              AND to_date >= %s
              AND docstatus = 1
            ORDER BY from_date DESC, name DESC
            LIMIT 1
            FOR UPDATE
            """,
            (self.employee, self.leave_type, lp.to_date, lp.from_date),
            as_dict=True,
        )
        if rows:
            return frappe.get_doc("Leave Allocation", rows[0].name)
        return None

    def on_cancel(self):
        frappe.db.sql("SELECT name FROM `tabEmployee` WHERE name = %s FOR UPDATE", (self.employee,))
        self.db_set("custom_status", "Cancelled")
        if self.leave_allocation:
            from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on

            date_difference = date_diff(self.work_end_date, self.work_from_date) + 1
            if self.half_day:
                date_difference -= 0.5
            frappe.db.sql("SELECT name FROM `tabLeave Allocation` WHERE name = %s FOR UPDATE", (self.leave_allocation,))
            leave_allocation = frappe.get_doc("Leave Allocation", self.leave_allocation)
            if leave_allocation:
                ledger_row = frappe.db.sql(
                    """
                    SELECT COALESCE(SUM(leaves), 0) AS total
                    FROM `tabLeave Ledger Entry`
                    WHERE employee = %s
                      AND leave_type = %s
                      AND transaction_type = 'Leave Allocation'
                      AND transaction_name = %s
                      AND is_expired = 0
                      AND docstatus = 1
                    """,
                    (self.employee, self.leave_type, leave_allocation.name),
                    as_dict=True,
                )
                alloc_balance = flt(ledger_row[0].total) if ledger_row else 0.0
                current_balance = flt(
                    get_leave_balance_on(self.employee, self.leave_type, leave_allocation.to_date)
                )
                if (
                    flt(leave_allocation.new_leaves_allocated) - date_difference < 0
                    or current_balance < date_difference
                    or alloc_balance < date_difference
                ):
                    frappe.throw(
                        _("Cannot cancel Comp-Off because {0} day(s) of credit have already been consumed or expired.").format(
                            date_difference
                        ),
                        frappe.ValidationError,
                    )
                leave_allocation.new_leaves_allocated = flt(leave_allocation.new_leaves_allocated) - date_difference
                leave_allocation.validate()
                leave_allocation.db_set("new_leaves_allocated", leave_allocation.new_leaves_allocated)
                leave_allocation.db_set("total_leaves_allocated", leave_allocation.total_leaves_allocated)
                create_additional_leave_ledger_entry(
                    leave_allocation, date_difference * -1, add_days(self.work_end_date, 1)
                )
