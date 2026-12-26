import calendar
import re
from datetime import date, timedelta

import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce
from frappe.utils import flt, get_datetime, get_datetime_str, getdate, time_diff_in_hours

from erpnext.setup.doctype.employee.employee import is_holiday

from hrms.hr.doctype.attendance_request.attendance_request import AttendanceRequest

from hrms_custom.hrms_custom.utils.attendance_request_guard import get_default_lwp_leave_type
from hrms_custom.utils.email_utils import get_hr_sender


class CustomAttendanceRequest(AttendanceRequest):
    def validate(self):
        if (
            not self.is_new()
            and getattr(self, "workflow_state", None) in ("Rejected", "Cancelled")
            and not any(self.has_value_changed(f) for f in ("employee", "from_date", "to_date"))
        ):
            return
        self._validate_single_date()
        self._validate_not_future_date()
        self._validate_holiday_request_type()
        self._set_notification_emails()

        if self._is_permission():
            from hrms.hr.utils import validate_active_employee, validate_dates

            validate_active_employee(self.employee)
            validate_dates(self, self.from_date, self.to_date, False)
            self._resolve_shift(raise_if_missing=False)
            if self._should_lock_employee_for_validation():
                self._acquire_employee_lock()
            self._validate_no_duplicate_permission()
            self._set_permission_window_from_actual_gap()
        else:
            self._resolve_shift()
            self._validate_and_compute_from_to_time()
            if self.get("half_day") and not self.get("half_day_date") and getdate(self.from_date) == getdate(self.to_date):
                self.half_day_date = self.from_date
            super().validate()
            if self._should_lock_employee_for_validation():
                self._acquire_employee_lock()

        self._validate_limit_at_apply()

    def validate_workflow(self):
        if self.flags.get("authorized_manager_transition"):
            return
        super().validate_workflow()

    def _validate_limit_at_apply(self):
        if self.docstatus != 0:
            return

        if getattr(self, "workflow_state", None) in ("Rejected", "Cancelled"):
            return

        if not self.is_new():
            relevant_fields = ("employee", "reason", "from_date", "to_date", "half_day")
            if not any(self.has_value_changed(f) for f in relevant_fields):
                return

        reason_type = _get_reason_type_doc(self)
        if not reason_type:
            return

        allocation = _get_allocation(self, reason_type.name)
        if not allocation:
            return

        used, current = _count_period_usage(self, reason_type, allocation, include_pending=True)
        limit = int(flt(allocation.monthly_limit))

        if used + current > limit:
            period_start_day = int(allocation.get("period_start_day") or 1)
            window_start, window_end = _get_period_window(self.from_date, period_start_day)
            frappe.throw(
                title=_("Attendance Request Limit Exceeded"),
                msg=_(
                    "Limit exceeded for <b>{type_name}</b> for cycle <b>{start}</b> to <b>{end}</b>.<br>"
                    "Allowed: {limit} | Already used/pending: {used} | Requested: {current} | Total would be: {total}"
                ).format(
                    type_name=reason_type.type_name,
                    start=window_start.strftime("%d-%b-%Y"),
                    end=window_end.strftime("%d-%b-%Y"),
                    limit=limit,
                    used=used,
                    current=current,
                    total=used + current,
                ),
            )

    def _validate_not_future_date(self):
        reason_type = _get_reason_type_doc(self)
        is_regularization = (
            self.reason == "Regularization"
            or (reason_type and reason_type.name == "Missed Attendance")
        )
        if is_regularization:
            if getdate(self.from_date) > getdate(frappe.utils.today()) or getdate(self.to_date) > getdate(frappe.utils.today()):
                frappe.throw(_("Regularization requests cannot be created for future dates."))

    def _validate_holiday_request_type(self):
        reason_type = _get_reason_type_doc(self)
        allows_holidays = (
            self.reason in ("On Duty", "Week Off Credit")
            or (reason_type and reason_type.name in ("On Duty", "Week Off Credit"))
        )
        if allows_holidays:
            self.include_holidays = 1
        else:
            self.include_holidays = 0
            current = getdate(self.from_date)
            end = getdate(self.to_date)
            while current <= end:
                if is_holiday(self.employee, current):
                    frappe.throw(
                        _("Attendance requests for holidays can only be submitted with Request Type 'On Duty' or 'Week Off Credit'.")
                    )
                current += timedelta(days=1)

    def before_submit(self):
        if getattr(self, "workflow_state", None) in ("Rejected", "Cancelled"):
            frappe.throw(
                _("Cannot submit a {0} Attendance Request.").format(self.workflow_state),
                frappe.ValidationError,
            )

        self._acquire_employee_lock()

        if self._is_permission():
            self._validate_no_duplicate_permission()
            window = _get_actual_window(self.employee, self.from_date, self.reason)
            if window["checkin_found"]:
                self.custom_permission_from_time = window["from_time"]
                self.custom_permission_to_time = window["to_time"]
                self.custom_permission_hours = window["hours"]

        _validate_reason_allocation(self)

        employee_user = frappe.db.get_value("Employee", self.employee, "user_id")
        if employee_user == frappe.session.user and frappe.session.user != "Administrator":
            frappe.throw(_("Self-approval for Attendance Requests is not allowed"))

    def on_submit(self):
        from hrms_custom.hrms_custom.utils.attendance_lock import bypass_attendance_lock_for_approval

        behavior = _get_attendance_behavior(self)

        with bypass_attendance_lock_for_approval():
            if behavior == "Tags Existing Attendance":
                self._tag_existing_attendance()
            else:
                self._smart_create_or_regularize_attendance()

    def before_cancel(self):
        self.ignore_linked_doctypes = ("Attendance",)
        # Document._cancel() sets self.docstatus = 2 before running before_cancel().
        before_doc = self.get_doc_before_save()
        prev_docstatus = (
            before_doc.docstatus
            if before_doc
            else frappe.db.get_value("Attendance Request", self.name, "docstatus")
        )
        if prev_docstatus == 1:
            employee_user = frappe.db.get_value("Employee", self.employee, "user_id")
            if employee_user == frappe.session.user and frappe.session.user != "Administrator":
                frappe.throw(_("You cannot cancel your own approved Attendance Request. Please contact your approver or HR."))
            if not self._is_permission():
                approved_comp_offs = frappe.get_all(
                    "Compensatory Leave Request",
                    filters={
                        "employee": self.employee,
                        "docstatus": 1,
                        "work_from_date": ["<=", self.to_date],
                        "work_end_date": [">=", self.from_date],
                    },
                    pluck="name",
                    limit=5,
                )
                if approved_comp_offs:
                    frappe.throw(
                        _(
                            "Cannot cancel Attendance Request {0} because approved Compensatory Leave Request(s) {1} cover {2}. "
                            "Please cancel the Compensatory Leave Request first."
                        ).format(frappe.bold(self.name), ", ".join(approved_comp_offs), self.from_date),
                        frappe.ValidationError,
                    )

    def on_cancel(self):
        from hrms_custom.hrms_custom.utils.attendance_lock import bypass_attendance_lock_for_approval

        behavior = _get_attendance_behavior(self)

        with bypass_attendance_lock_for_approval():
            if behavior == "Tags Existing Attendance":
                self._remove_attendance_tags()
            else:
                self._smart_cancel_attendance()

        pre_state = self._load_pre_request_attendance_state()
        had_late_or_present = any(
            frappe.utils.cint(v.get("custom_late_lop_applied"))
            or frappe.utils.cint(v.get("custom_late_grace_used"))
            or v.get("status") == "Present"
            for v in pre_state.values()
            if isinstance(v, dict)
        )
        if self._is_permission() or had_late_or_present:
            self._reevaluate_late_lop_cycles()

    def on_update(self):
        self._send_workflow_notification()

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _is_permission(self):
        reason_type = _get_reason_type_doc(self)
        return bool(reason_type) and reason_type.attendance_behavior == "Tags Existing Attendance"

    def _validate_single_date(self):
        if self.from_date != self.to_date:
            frappe.throw(
                _(
                    "This request type is allowed only for a single date. "
                    "From Date and To Date must be the same."
                )
            )

    def _set_notification_emails(self):
        """Snapshot recipient addresses at save time for the Value Change
        notifications on workflow_state. If the reporting manager changes
        before approval, the mail still goes to whoever was the manager
        when this was last saved — same trade-off TA Claims already
        accepts. Missing reports_to (46/250 employees) or a missing
        user_id is not an error: the field is simply left empty and that
        notification recipient doesn't fire."""
        employee = frappe.db.get_value(
            "Employee",
            self.employee,
            ["user_id", "company_email", "prefered_email", "reports_to"],
            as_dict=True,
        )
        if not employee:
            return

        self.custom_employee_email = (
            employee.user_id or employee.company_email or employee.prefered_email
        )

        if employee.reports_to:
            mgr = frappe.db.get_value(
                "Employee",
                employee.reports_to,
                ["user_id", "company_email", "prefered_email"],
                as_dict=True,
            )
            if mgr:
                self.custom_reporting_manager_email = (
                    mgr.user_id or mgr.company_email or mgr.prefered_email
                )

    def _send_workflow_notification(self):
        """Notify on a workflow_state transition to Pending Approval /
        Approved / Rejected. Code-triggered rather than a Notification
        doctype record so the sender reads HR Settings live via
        get_hr_sender() on every send, matching how LOP / Missing
        Attendance / Holiday mail already works — Notification.sender is
        a static Link to Email Account captured at save time, so it
        would not pick up a later change to HR Settings' sender address.

        has_value_changed() returns True unconditionally on first insert
        (no prior save to compare against), but the initial workflow_state
        is always Draft, which matches none of the branches below, so
        nothing sends on creation - only on an actual transition into one
        of the three notified states."""
        if not self.has_value_changed("workflow_state"):
            return

        if not frappe.db.get_single_value("HR Settings", "custom_enable_attendance_request_email"):
            return

        link = f"{frappe.utils.get_url()}/app/attendance-request/{self.name}"
        explanation = self.explanation or "—"

        if self.workflow_state == "Pending Approval":
            recipient = self.custom_reporting_manager_email
            subject = f"Action Required: {self.reason} Request Awaiting Your Approval - {self.employee_name}"
            message = (
                f"A new {self.reason} request requires your approval.<br><br>\n"
                f"<b>Employee:</b> {self.employee_name}<br>\n"
                f"<b>Request Type:</b> {self.reason}<br>\n"
                f"<b>From Date:</b> {self.from_date}<br>\n"
                f"<b>To Date:</b> {self.to_date}<br>\n"
                f"<b>Explanation:</b> {explanation}<br><br>\n"
                f'<a href="{link}" style="color:#2490ef;">View Request: {self.name}</a>'
            )
        elif self.workflow_state == "Approved":
            recipient = self.custom_employee_email
            subject = f"Your {self.reason} Request Has Been Approved - {self.name}"
            message = (
                f"Hi {self.employee_name},<br><br>\n"
                f"Your {self.reason} request has been <b>approved</b>.<br><br>\n"
                f"<b>Request Type:</b> {self.reason}<br>\n"
                f"<b>From Date:</b> {self.from_date}<br>\n"
                f"<b>To Date:</b> {self.to_date}<br>\n"
                f"<b>Explanation:</b> {explanation}<br><br>\n"
                f'<a href="{link}" style="color:#2490ef;">View Request: {self.name}</a>'
            )
        elif self.workflow_state == "Rejected":
            recipient = self.custom_employee_email
            subject = f"Your {self.reason} Request Has Been Rejected - {self.name}"
            message = (
                f"Hi {self.employee_name},<br><br>\n"
                f"Your {self.reason} request has been <b>rejected</b>.<br><br>\n"
                f"<b>Request Type:</b> {self.reason}<br>\n"
                f"<b>From Date:</b> {self.from_date}<br>\n"
                f"<b>To Date:</b> {self.to_date}<br>\n"
                f"<b>Explanation:</b> {explanation}<br><br>\n"
                f'<a href="{link}" style="color:#2490ef;">View Request: {self.name}</a>'
            )
        else:
            return

        if not recipient:
            return

        try:
            frappe.sendmail(
                recipients=[recipient],
                sender=get_hr_sender(),
                subject=subject,
                message=message,
            )
        except Exception:
            frappe.log_error(title="Attendance Request Email Failed", message=frappe.get_traceback())

    def _requires_from_to_time(self):
        if self._is_permission():
            return False
        reason_type = _get_reason_type_doc(self)
        if self.reason in ("Regularization", "On Duty"):
            return True
        if reason_type and reason_type.name in ("Missed Attendance", "On Duty"):
            return True
        return False

    def _compute_from_to_window(self):
        if not self._requires_from_to_time():
            return None, None, None
        from_time = self.get("custom_from_time")
        to_time = self.get("custom_to_time")
        if not from_time or not to_time:
            frappe.throw(
                _("From Time and To Time are required for {0} requests.").format(self.reason)
            )
        from_dt = get_datetime(f"{self.from_date} {from_time}")
        to_dt = get_datetime(f"{self.from_date} {to_time}")
        shift_doc = _get_shift_doc(self.employee, self.from_date)
        shift_start = get_datetime(f"{self.from_date} {shift_doc.start_time}")
        shift_end = get_datetime(f"{self.from_date} {shift_doc.end_time}")
        is_overnight = shift_end <= shift_start
        if is_overnight:
            shift_end = shift_end + timedelta(days=1)
            # Post-midnight slice (e.g. 01:00–05:00 on a 22:00–06:00 shift) belongs to the next calendar day.
            if from_dt < shift_start and to_dt > from_dt and (to_dt + timedelta(days=1)) <= shift_end:
                from_dt = from_dt + timedelta(days=1)
                to_dt = to_dt + timedelta(days=1)
        if to_dt <= from_dt:
            if is_overnight:
                to_dt = to_dt + timedelta(days=1)
            else:
                frappe.throw(
                    _("To Time must be after From Time for shift {0}.").format(shift_doc.name)
                )
        hours = flt((to_dt - from_dt).total_seconds() / 3600.0, 2)
        return from_dt, to_dt, hours

    def _is_on_duty(self):
        reason_type = _get_reason_type_doc(self)
        return self.reason == "On Duty" or (bool(reason_type) and reason_type.name == "On Duty")

    def _is_work_from_home(self):
        reason_type = _get_reason_type_doc(self)
        return self.reason == "Work From Home" or (
            bool(reason_type) and reason_type.name == "Work From Home Allowance"
        )

    def _get_shift_actual_window(self, shift_doc):
        att_date = getdate(self.from_date)
        s_start = get_datetime(f"{att_date} {shift_doc.start_time}")
        s_end = get_datetime(f"{att_date} {shift_doc.end_time}")
        if s_end <= s_start:
            s_end = s_end + timedelta(days=1)
        before_mins = frappe.utils.cint(shift_doc.begin_check_in_before_shift_start_time)
        after_mins = frappe.utils.cint(shift_doc.allow_check_out_after_shift_end_time)
        return (
            s_start - timedelta(minutes=before_mins),
            s_end + timedelta(minutes=after_mins),
        )

    def _get_shift_punch_state(self, window_start, window_end):
        rows = frappe.get_all(
            "Employee Checkin",
            filters={
                "employee": self.employee,
                "time": ["between", [window_start, window_end]],
            },
            fields=["log_type", "time", "custom_auto_closed"],
            order_by="time asc, creation asc",
        )
        intervals = []
        open_in = None
        has_auto_closed_out = False
        for r in rows:
            if frappe.utils.cint(r.custom_auto_closed):
                if r.log_type == "OUT":
                    has_auto_closed_out = True
                continue
            t = get_datetime(r.time)
            if r.log_type == "IN":
                if open_in is None:
                    open_in = t
            elif r.log_type == "OUT" and open_in is not None:
                if t > open_in:
                    intervals.append((open_in, t))
                open_in = None
        return intervals, open_in, has_auto_closed_out

    def _get_paired_punch_intervals(self, window_start, window_end):
        intervals, _open_in, _has_auto_closed = self._get_shift_punch_state(window_start, window_end)
        return intervals

    def _compute_on_duty_effective_hours(self, shift_doc, from_dt, to_dt, base_hours):
        """Merge On Duty [from_dt, to_dt] with real paired punch intervals, and bridge
        an unpaired real morning IN punch (open_in < from_dt) to to_dt when the employee
        went on duty without punching OUT."""
        w_start, w_end = self._get_shift_actual_window(shift_doc)
        punch_intervals, open_in_dt, has_auto_closed_out = self._get_shift_punch_state(w_start, w_end)
        all_intervals = [(from_dt, to_dt)] + list(punch_intervals)
        bridged_open_in = False
        if open_in_dt is not None and open_in_dt < from_dt:
            all_intervals.append((open_in_dt, to_dt))
            bridged_open_in = True
        effective_hours = (
            self._merge_intervals_hours(all_intervals)
            if (punch_intervals or bridged_open_in)
            else base_hours
        )
        return effective_hours, punch_intervals, (open_in_dt is not None), has_auto_closed_out, bridged_open_in

    @staticmethod
    def _merge_intervals_hours(intervals):
        if not intervals:
            return 0.0
        sorted_iv = sorted(intervals, key=lambda x: x[0])
        merged = [sorted_iv[0]]
        for start, end in sorted_iv[1:]:
            prev_s, prev_e = merged[-1]
            if start <= prev_e:
                merged[-1] = (prev_s, max(prev_e, end))
            else:
                merged.append((start, end))
        total_sec = sum((e - s).total_seconds() for s, e in merged if e > s)
        return flt(total_sec / 3600.0, 2)

    def _validate_and_compute_from_to_time(self):
        if not self._requires_from_to_time():
            return
        from_dt, to_dt, hours = self._compute_from_to_window()
        shift_doc = _get_shift_doc(self.employee, self.from_date)

        # Catch AM/PM entry typos on daytime shifts (e.g. 04:00-06:00 instead of 16:00-18:00)
        # without blocking night-shift post-midnight slices or legitimate evening On Duty.
        att_date = getdate(self.from_date)
        shift_start_dt = get_datetime(f"{att_date} {shift_doc.start_time}")
        shift_end_dt = get_datetime(f"{att_date} {shift_doc.end_time}")
        if shift_end_dt > shift_start_dt and (
            from_dt < shift_start_dt - timedelta(hours=3)
            or to_dt <= shift_start_dt - timedelta(hours=2)
        ):
            frappe.throw(
                _(
                    "Requested time ({0} – {1}) appears to be outside your daytime {2} ({3} – {4}). "
                    "Please check AM/PM (use 24-hour format, e.g., 16:00 for 4:00 PM)."
                ).format(
                    from_dt.strftime("%H:%M"),
                    to_dt.strftime("%H:%M"),
                    shift_doc.name,
                    str(shift_doc.start_time)[:5],
                    str(shift_doc.end_time)[:5],
                )
            )

        effective_hours = hours
        has_open_punch_only = False
        has_auto_closed_out = False
        punch_intervals = []
        if self._is_on_duty():
            effective_hours, punch_intervals, has_open_in, has_auto_closed_out, bridged_open_in = (
                self._compute_on_duty_effective_hours(shift_doc, from_dt, to_dt, hours)
            )
            if not punch_intervals and not bridged_open_in and getdate(self.from_date) >= getdate(frappe.utils.today()) and has_open_in:
                has_open_punch_only = True

        self._effective_working_hours = effective_hours

        absent_thresh = flt(shift_doc.working_hours_threshold_for_absent)
        half_day_thresh = flt(shift_doc.working_hours_threshold_for_half_day)

        if not has_open_punch_only and absent_thresh > 0 and effective_hours < absent_thresh:
            extra_hint = ""
            if not punch_intervals:
                if not has_auto_closed_out and self._is_on_duty():
                    att_d = getdate(self.from_date)
                    has_auto_closed_out = bool(
                        frappe.db.exists(
                            "Employee Checkin",
                            {
                                "employee": self.employee,
                                "log_type": "OUT",
                                "custom_auto_closed": 1,
                                "time": ["between", [f"{att_d} 00:00:00", f"{att_d} 23:59:59"]],
                            },
                        )
                    )
                if has_auto_closed_out:
                    extra_hint = _(" Checkout appears to be auto-closed. If you forgot to check out, please apply Regularization instead.")
            frappe.throw(
                _(
                    "Requested working hours ({0}h) are below the absent threshold ({1}h) for shift {2}.{3}"
                ).format(effective_hours, absent_thresh, shift_doc.name, extra_hint)
            )

        if half_day_thresh > 0 and effective_hours < half_day_thresh:
            self.half_day = 1
            self.half_day_date = self.from_date
        else:
            self.half_day = 0
            self.half_day_date = None

    def _resolve_shift(self, raise_if_missing=True):
        """Shift is hidden on the employee PWA, so it's never set from that
        form. Resolve it server-side from the employee's active Shift
        Assignment for the date, same as the shift lookups already used for
        the permission-gap and half-day-threshold calculations. Desk users
        who pick a shift explicitly are left alone."""
        shift_doc = _get_shift_doc(self.employee, self.from_date, raise_if_missing=raise_if_missing)
        if shift_doc and not self.shift:
            self.shift = shift_doc.name
        return shift_doc

    def _should_lock_employee_for_validation(self):
        if not self.employee:
            return False
        if self.is_new():
            return True
        return any(
            self.has_value_changed(f)
            for f in ("employee", "reason", "from_date", "to_date", "half_day")
        )

    def _acquire_employee_lock(self):
        if not self.employee:
            return
        frappe.db.sql("SELECT name FROM `tabEmployee` WHERE name = %s FOR UPDATE", (self.employee,))

    def _set_permission_window_from_actual_gap(self):
        """Late In / Early Out are computed from real Employee Checkin data
        when available. Pre-apply before check-in/check-out is allowed with
        0.0 hours; the window is populated once the punch arrives."""
        window = _get_actual_window(self.employee, self.from_date, self.reason)
        if window["checkin_found"]:
            self.custom_permission_from_time = window["from_time"]
            self.custom_permission_to_time = window["to_time"]
            self.custom_permission_hours = window["hours"]

            if self.docstatus == 0 and window["hours"] <= 0:
                frappe.throw(
                    _("No late check-in or early check-out gap found for {0}.").format(
                        self.from_date
                    )
                )
        else:
            self.custom_permission_from_time = None
            self.custom_permission_to_time = None
            self.custom_permission_hours = 0.0

            if self.docstatus == 0:
                existing_att_status = frappe.db.get_value(
                    "Attendance",
                    {
                        "employee": self.employee,
                        "attendance_date": self.from_date,
                        "docstatus": ["!=", 2],
                    },
                    "status",
                )
                if existing_att_status == "Absent":
                    frappe.throw(
                        _(
                            "No check-in found for {0} and attendance is already marked Absent. "
                            "Please apply Regularization instead."
                        ).format(self.from_date)
                    )

    def _validate_no_duplicate_permission(self):
        """Block duplicate Permission requests for the same employee and date (any type)."""
        reason_type = _get_reason_type_doc(self)
        if not reason_type:
            return

        reasons = frappe.get_all(
            "Attendance Reason",
            filters={"attendance_reason_type": reason_type.name},
            pluck="name",
        )
        legacy_reasons = frappe.get_all(
            "Attendance Reason Type Detail",
            filters={"parent": reason_type.name},
            pluck="reason",
        )
        sibling_reasons = list(
            set(reasons + legacy_reasons + ([self.reason] if self.reason else []))
        )
        if not sibling_reasons:
            return

        from_d = getdate(self.from_date)
        to_d = getdate(self.to_date or self.from_date)

        Request = frappe.qb.DocType("Attendance Request")
        query = (
            frappe.qb.from_(Request)
            .select(Request.name, Request.reason, Request.workflow_state, Request.docstatus)
            .where(
                (Request.employee == self.employee)
                & (Request.from_date <= to_d)
                & (Request.to_date >= from_d)
                & (Request.reason.isin(sibling_reasons))
                & (Request.docstatus < 2)
                & (~Coalesce(Request.workflow_state, "").isin(["Rejected", "Cancelled"]))
                & (Request.name != (self.name or ""))
            )
            .for_update()
        )
        existing = query.run(as_dict=True)
        if existing:
            dup = existing[0]
            state_label = dup.workflow_state or ("Approved" if dup.docstatus == 1 else "Pending Approval")
            frappe.throw(
                _(
                    "A <b>{0}</b> ({1}) permission request already exists for "
                    "<b>{2}</b> on <b>{3}</b> ({4}). Only one permission "
                    "(Late In or Early Out) is allowed per date. "
                    "Please cancel the existing request before creating a new one."
                ).format(
                    dup.reason or self.reason,
                    state_label,
                    self.employee_name or self.employee,
                    self.from_date,
                    dup.name,
                )
            )

    def status_unchanged(self, attendance_date):
        """Allow regularizing a Present row that still carries missing-checkout or stale half_day_status."""
        if not super().status_unchanged(attendance_date):
            return False
        attendance_doc = self.get_attendance_doc(attendance_date)
        if not attendance_doc:
            return False
        if frappe.utils.cint(attendance_doc.get("custom_absent_due_to_missing_checkout")) == 1:
            return False
        if attendance_doc.get("half_day_status") == "Absent":
            return False
        return True

    def validate_request_overlap(self):
        """Exclude rejected requests from overlap checks so employees can reapply."""
        if not self.name:
            self.name = "New Attendance Request"

        Request = frappe.qb.DocType("Attendance Request")
        query = (
            frappe.qb.from_(Request)
            .select(Request.name)
            .where(
                (Request.employee == self.employee)
                & (Request.docstatus < 2)
                & (~Coalesce(Request.workflow_state, "").isin(["Rejected", "Cancelled"]))
                & (Request.name != self.name)
                & (self.to_date >= Request.from_date)
                & (self.from_date <= Request.to_date)
            )
        )

        perm_reasons = _get_permission_reason_names()
        if perm_reasons and not self._is_permission():
            query = query.where(~Request.reason.isin(perm_reasons))

        if self.shift:
            query = query.where((Request.shift == self.shift) | Request.shift.isnull())

        overlapping_request = query.run(as_dict=True)

        if overlapping_request:
            self.throw_overlap_error(overlapping_request[0].name)

    def has_leave_record(self, attendance_date: str) -> str | None:
        """Allow a half-day Attendance Request on a date that has an approved
        half-day Leave Application on that exact date, while blocking full-day
        requests and full-day leave dates (including full-day portions of a
        multi-day Leave Application that has half_day=1 on a different date)."""
        att_date = getdate(attendance_date)
        ar_is_half_day = bool(self.get("half_day")) and (
            not self.get("half_day_date") or getdate(self.half_day_date) == att_date
        )
        leaves = frappe.get_all(
            "Leave Application",
            filters={
                "employee": self.employee,
                "docstatus": 1,
                "from_date": ("<=", att_date),
                "to_date": (">=", att_date),
                "status": "Approved",
            },
            fields=["name", "half_day", "half_day_date"],
        )
        for la in leaves:
            leave_is_half_day = bool(frappe.utils.cint(la.half_day)) and (
                not la.half_day_date or getdate(la.half_day_date) == att_date
            )
            if ar_is_half_day and leave_is_half_day:
                continue
            return la.name
        return None

    def get_attendance_doc(self, attendance_date: str):
        """Fall back to shift-agnostic lookup when shift-filtered lookup finds
        nothing, since Leave Application creates Attendance with shift=NULL."""
        att_date = getdate(attendance_date)
        attendance = None
        if self.shift:
            attendance = frappe.db.exists(
                "Attendance",
                {
                    "employee": self.employee,
                    "attendance_date": att_date,
                    "docstatus": ("!=", 2),
                    "shift": self.shift,
                },
            )
        if not attendance:
            attendance = frappe.db.exists(
                "Attendance",
                {
                    "employee": self.employee,
                    "attendance_date": att_date,
                    "docstatus": ("!=", 2),
                },
            )
        return frappe.get_doc("Attendance", attendance) if attendance else None

    def _smart_create_or_regularize_attendance(self):
        """
        For 'Creates Attendance' type reasons (e.g. Regularization, On Duty, Work From Home):
          - If an Absent or Half Day record already exists for a date (and is
            not linked to a Leave Application) -> update it to Present / Work From Home / Half Day
            based on From Time / To Time and Shift Type thresholds, preserving existing punches.
          - If no record exists yet (future / unprocessed date) -> let parent
            create a fresh record via super().on_submit(), then sync links & times.
        """
        current = getdate(self.from_date)
        end = getdate(self.to_date)
        attendance_meta = frappe.get_meta("Attendance")
        has_unprocessed_dates = False
        from_dt, to_dt, hours = self._compute_from_to_window()
        bridged_open_in = False
        od_has_auto_closed_out = False
        if self._is_on_duty() and hours is not None:
            shift_doc = _get_shift_doc(self.employee, self.from_date)
            hours, _pi, _hoi, od_has_auto_closed_out, bridged_open_in = (
                self._compute_on_duty_effective_hours(shift_doc, from_dt, to_dt, hours)
            )

        import json

        pre_state = self._load_pre_request_attendance_state()
        att_fields = ["name", "docstatus", "status", "leave_application", "in_time", "out_time", "working_hours"]
        for optional_field in (
            "leave_type",
            "half_day_status",
            "custom_late_lop_applied",
            "custom_late_grace_used",
            "custom_absent_due_to_missing_checkout",
        ):
            if attendance_meta.has_field(optional_field):
                att_fields.append(optional_field)

        def _snapshot(att_row, key):
            if key not in pre_state:
                pre_state[key] = {
                    "name": att_row.name,
                    "status": att_row.status,
                    "leave_type": att_row.get("leave_type"),
                    "half_day_status": att_row.get("half_day_status"),
                    "working_hours": flt(att_row.get("working_hours")),
                    "in_time": get_datetime_str(att_row.in_time) if att_row.in_time else None,
                    "out_time": get_datetime_str(att_row.out_time) if att_row.out_time else None,
                    "custom_late_lop_applied": frappe.utils.cint(att_row.get("custom_late_lop_applied")),
                    "custom_late_grace_used": frappe.utils.cint(att_row.get("custom_late_grace_used")),
                    "custom_absent_due_to_missing_checkout": frappe.utils.cint(
                        att_row.get("custom_absent_due_to_missing_checkout")
                    ),
                }

        while current <= end:
            is_half_day_date = bool(self.get("half_day")) and (
                not self.get("half_day_date") or getdate(self.half_day_date) == current
            )
            if is_half_day_date:
                new_status = "Half Day"
            elif self._is_work_from_home():
                new_status = "Work From Home"
            else:
                new_status = "Present"

            existing = frappe.db.get_value(
                "Attendance",
                {
                    "employee": self.employee,
                    "attendance_date": current,
                    "docstatus": ["!=", 2],
                },
                att_fields,
                as_dict=True,
            )

            if existing:
                date_key = str(current)
                link_update = {}
                if attendance_meta.has_field("custom_attendance_request"):
                    link_update["custom_attendance_request"] = self.name
                if attendance_meta.has_field("attendance_request"):
                    link_update["attendance_request"] = self.name

                if existing.status in ("Absent", "Half Day") and not existing.leave_application:
                    _snapshot(existing, date_key)
                    update = {"status": new_status}
                    if new_status == "Half Day":
                        update["half_day_status"] = "Absent"
                        update["leave_type"] = get_default_lwp_leave_type()
                    else:
                        update["leave_type"] = None
                        update["half_day_status"] = None

                    for flag_field, reset_val in (
                        ("custom_late_lop_applied", 0),
                        ("custom_late_grace_used", 0),
                    ):
                        if attendance_meta.has_field(flag_field):
                            update[flag_field] = reset_val

                    if (
                        bridged_open_in
                        and new_status == "Present"
                        and attendance_meta.has_field("custom_absent_due_to_missing_checkout")
                    ):
                        update["custom_absent_due_to_missing_checkout"] = 0

                    if hours is not None:
                        update["working_hours"] = hours
                    if from_dt and not existing.in_time:
                        update["in_time"] = from_dt
                    if to_dt:
                        replace_auto_out = bool(bridged_open_in and od_has_auto_closed_out)
                        if not replace_auto_out and existing.out_time and existing.get("custom_absent_due_to_missing_checkout"):
                            replace_auto_out = bool(
                                frappe.db.exists(
                                    "Employee Checkin",
                                    {
                                        "employee": self.employee,
                                        "log_type": "OUT",
                                        "custom_auto_closed": 1,
                                        "time": existing.out_time,
                                    },
                                )
                            )
                        if not existing.out_time or replace_auto_out:
                            update["out_time"] = to_dt
                    update.update(link_update)

                    frappe.db.set_value(
                        "Attendance",
                        existing.name,
                        update,
                        update_modified=True,
                    )
                    if existing.docstatus == 0:
                        att_doc = frappe.get_doc("Attendance", existing.name)
                        att_doc.flags.ignore_permissions = True
                        att_doc.submit()

                    frappe.msgprint(
                        _(
                            "Attendance for <b>{0}</b> on <b>{1}</b> "
                            "updated from <b>{2} → {3}</b>."
                        ).format(
                            self.employee_name or self.employee,
                            current,
                            existing.status,
                            new_status,
                        ),
                        indicator="green",
                        title=_("Attendance Regularized"),
                    )
                elif existing.status == "Half Day" and existing.leave_application:
                    _snapshot(existing, date_key)
                    update = dict(link_update)
                    if existing.get("half_day_status") == "Absent":
                        update["half_day_status"] = "Present"
                        if is_half_day_date:
                            pre_state[date_key]["covered_half_day_leave"] = True
                            for flag_field, reset_val in (
                                ("custom_late_lop_applied", 0),
                                ("custom_late_grace_used", 0),
                            ):
                                if attendance_meta.has_field(flag_field):
                                    update[flag_field] = reset_val
                            if hours is not None:
                                update["working_hours"] = hours
                            if from_dt and not existing.in_time:
                                update["in_time"] = from_dt
                            if to_dt and not existing.out_time:
                                update["out_time"] = to_dt
                    if update:
                        frappe.db.set_value(
                            "Attendance",
                            existing.name,
                            update,
                            update_modified=True,
                        )
                    if existing.docstatus == 0:
                        att_doc = frappe.get_doc("Attendance", existing.name)
                        att_doc.flags.ignore_permissions = True
                        att_doc.submit()
                elif existing.status in ("Present", "Work From Home") and not existing.leave_application:
                    # Never downgrade a full-day Present row to Half Day (nor switch Present -> WFH,
                    # which would hide late arrivals from late_lop_engine); link AR and clean stale flags.
                    _snapshot(existing, date_key)
                    update = dict(link_update)
                    if existing.status == "Present" and existing.get("half_day_status") == "Absent":
                        update["half_day_status"] = None
                    if new_status != "Half Day" and attendance_meta.has_field("custom_late_lop_applied"):
                        update["custom_late_lop_applied"] = 0
                    if update:
                        frappe.db.set_value(
                            "Attendance",
                            existing.name,
                            update,
                            update_modified=True,
                        )
                    if existing.docstatus == 0:
                        att_doc = frappe.get_doc("Attendance", existing.name)
                        att_doc.flags.ignore_permissions = True
                        att_doc.submit()
            else:
                has_unprocessed_dates = True

            current += timedelta(days=1)

        if pre_state:
            self._save_pre_request_attendance_state(pre_state)

        if has_unprocessed_dates:
            super().on_submit()
            created_rows = frappe.get_all(
                "Attendance",
                filters={"employee": self.employee, "attendance_request": self.name, "docstatus": 1},
                fields=["name", "attendance_date", "status", "in_time", "out_time"],
            )
            created_state_added = False
            for row in created_rows:
                sync_update = {}
                if attendance_meta.has_field("custom_attendance_request"):
                    sync_update["custom_attendance_request"] = self.name
                if row.status == "Half Day":
                    sync_update["half_day_status"] = "Absent"
                    sync_update["leave_type"] = get_default_lwp_leave_type()
                if hours is not None:
                    sync_update["working_hours"] = hours
                if from_dt and not row.in_time:
                    sync_update["in_time"] = from_dt
                if to_dt and not row.out_time:
                    sync_update["out_time"] = to_dt
                if sync_update:
                    frappe.db.set_value("Attendance", row.name, sync_update, update_modified=True)
                date_key = str(getdate(row.attendance_date)) if row.attendance_date else None
                if date_key and date_key not in pre_state:
                    pre_state[date_key] = {
                        "name": row.name,
                        "created_by_request": True,
                    }
                    created_state_added = True
            if created_state_added:
                self._save_pre_request_attendance_state(pre_state)


    def _smart_cancel_attendance(self):
        """
        Reverse of _smart_create_or_regularize_attendance:
          - Linked rows with a leave_application or a status no longer matching
            what this request set: keep status unchanged and clear
            custom_attendance_request.
          - Linked rows still matching what this request set (and no
            leave_application): revert to Half Day if half_day_status == 'Absent'
            and custom_absent_due_to_missing_checkout is not set, else Absent;
            clear custom_attendance_request.
          - Dates with no linked row: cancel via super().on_cancel().
        """
        current = getdate(self.from_date)
        end = getdate(self.to_date)
        attendance_meta = frappe.get_meta("Attendance")
        has_super_created = False
        expected_status = "Work From Home" if self._is_work_from_home() else "Present"

        fields = ["name", "status", "leave_application", "half_day_status", "shift"]
        if attendance_meta.has_field("custom_absent_due_to_missing_checkout"):
            fields.append("custom_absent_due_to_missing_checkout")

        pre_state = self._load_pre_request_attendance_state()

        while current <= end:
            is_half_day_date = bool(self.get("half_day")) and (
                not self.get("half_day_date") or getdate(self.half_day_date) == current
            )
            if is_half_day_date:
                expected_status = "Half Day"
            else:
                expected_status = "Work From Home" if self._is_work_from_home() else "Present"

            filters = {
                "employee": self.employee,
                "attendance_date": current,
                "docstatus": ["!=", 2],
            }

            if attendance_meta.has_field("custom_attendance_request"):
                filters["custom_attendance_request"] = self.name

            existing = frappe.db.get_value(
                "Attendance",
                filters,
                fields,
                as_dict=True,
            )

            if existing:
                update = {}
                snap = pre_state.get(str(current))
                if snap and snap.get("name") == existing.name and snap.get("created_by_request"):
                    has_super_created = True
                    current += timedelta(days=1)
                    continue
                if not existing.leave_application and existing.status == expected_status:
                    # Prefer the exact pre-request snapshot so Holidays / plain Absent rows are restored accurately.
                    if snap and snap.get("name") == existing.name:
                        update["status"] = snap.get("status")
                        update["half_day_status"] = snap.get("half_day_status")
                        leave_type_val = snap.get("leave_type")
                        if (
                            snap.get("status") == "Half Day"
                            and existing.get("custom_absent_due_to_missing_checkout")
                            and not leave_type_val
                        ):
                            from hrms_custom.hrms_custom.utils.force_absent_missing_checkout import (
                                _is_holiday_or_weekly_off,
                            )

                            if not _is_holiday_or_weekly_off(self.employee, current, existing.get("shift")):
                                leave_type_val = get_default_lwp_leave_type()
                        update["leave_type"] = leave_type_val
                        if attendance_meta.has_field("custom_late_lop_applied"):
                            update["custom_late_lop_applied"] = frappe.utils.cint(snap.get("custom_late_lop_applied"))
                        if attendance_meta.has_field("custom_late_grace_used"):
                            update["custom_late_grace_used"] = frappe.utils.cint(snap.get("custom_late_grace_used"))
                        if (
                            "custom_absent_due_to_missing_checkout" in snap
                            and attendance_meta.has_field("custom_absent_due_to_missing_checkout")
                        ):
                            update["custom_absent_due_to_missing_checkout"] = frappe.utils.cint(
                                snap.get("custom_absent_due_to_missing_checkout")
                            )
                    elif existing.get("custom_absent_due_to_missing_checkout"):
                        from hrms_custom.hrms_custom.utils.force_absent_missing_checkout import (
                            _is_holiday_or_weekly_off,
                        )

                        if not _is_holiday_or_weekly_off(self.employee, current, existing.get("shift")):
                            update["status"] = "Half Day"
                            update["half_day_status"] = "Absent"
                            update["leave_type"] = get_default_lwp_leave_type()
                    elif existing.half_day_status == "Absent" and expected_status != "Half Day":
                        update["status"] = "Half Day"
                    else:
                        update["status"] = "Absent"
                        update["half_day_status"] = None
                        update["leave_type"] = None
                elif (
                    existing.leave_application
                    and snap
                    and snap.get("name") == existing.name
                    and snap.get("covered_half_day_leave")
                ):
                    update["half_day_status"] = snap.get("half_day_status") or "Absent"
                    update["working_hours"] = flt(snap.get("working_hours"))
                    update["in_time"] = snap.get("in_time")
                    update["out_time"] = snap.get("out_time")
                    if attendance_meta.has_field("custom_late_lop_applied"):
                        update["custom_late_lop_applied"] = frappe.utils.cint(snap.get("custom_late_lop_applied"))
                    if attendance_meta.has_field("custom_late_grace_used"):
                        update["custom_late_grace_used"] = frappe.utils.cint(snap.get("custom_late_grace_used"))

                if attendance_meta.has_field("custom_attendance_request"):
                    update["custom_attendance_request"] = None
                if attendance_meta.has_field("attendance_request"):
                    update["attendance_request"] = None

                if update:
                    frappe.db.set_value(
                        "Attendance",
                        existing.name,
                        update,
                        update_modified=True,
                    )
            else:
                # No tagged record found; super() may have created one.
                has_super_created = True

            current += timedelta(days=1)

        if has_super_created:
            super().on_cancel()

    def _tag_existing_attendance(self):
        """Used for 'Tags Existing Attendance' behavior (Permission type).
        Supports pre-approval before Auto Attendance runs: if no Attendance
        exists yet, approval succeeds and Attendance is tagged automatically
        when processed later."""
        att = frappe.db.get_value(
            "Attendance",
            {
                "employee": self.employee,
                "attendance_date": self.from_date,
                "docstatus": ["!=", 2],
            },
            ["name", "status"],
            as_dict=True,
        )

        if not att:
            frappe.msgprint(
                _(
                    "<b>{0}</b> permission for <b>{1}</b> on <b>{2}</b> has been "
                    "pre-approved. It will be linked automatically once attendance is processed."
                ).format(
                    self.reason,
                    self.employee_name or self.employee,
                    self.from_date,
                ),
                indicator="green",
                title=_("Permission Pre-Approved"),
            )
            return

        if att.status == "Absent":
            frappe.throw(
                _(
                    "Cannot approve <b>{0}</b> permission because <b>{1}</b> is marked "
                    "<b>Absent</b> on <b>{2}</b>. Please reject this request and ask the "
                    "employee to apply for Regularization instead."
                ).format(
                    self.reason,
                    self.employee_name or self.employee,
                    self.from_date,
                )
            )

        self._apply_permission_tags_to_attendance(att.name, notify=True)

    def _apply_permission_tags_to_attendance(self, attendance_name, notify=True):
        attendance_meta = frappe.get_meta("Attendance")
        perm_hours = flt(self.get("custom_permission_hours"))
        update = {
            "custom_permission_hours": perm_hours,
        }

        if attendance_meta.has_field("custom_permission_type"):
            update["custom_permission_type"] = self.reason

        existing_links = frappe.db.get_value(
            "Attendance",
            attendance_name,
            [
                f
                for f in ("custom_attendance_request", "attendance_request")
                if attendance_meta.has_field(f)
            ]
            or ["name"],
            as_dict=True,
        ) or {}

        if attendance_meta.has_field("custom_attendance_request") and not existing_links.get("custom_attendance_request"):
            update["custom_attendance_request"] = self.name
        if attendance_meta.has_field("attendance_request") and not existing_links.get("attendance_request"):
            update["attendance_request"] = self.name

        if attendance_meta.has_field("custom_permission_request"):
            update["custom_permission_request"] = self.name

        if attendance_meta.has_field("custom_permission_regularized"):
            update["custom_permission_regularized"] = 1

        reason_str = (self.reason or "").lower()
        if perm_hours > 0:
            if "late" in reason_str:
                update["late_entry"] = 1
            elif "early" in reason_str:
                update["early_exit"] = 1

        frappe.db.set_value("Attendance", attendance_name, update, update_modified=True)

        if notify:
            frappe.msgprint(
                _(
                    "Attendance tagged with <b>{0}</b> permission of "
                    "<b>{1} hour(s)</b> on {2}."
                ).format(
                    self.reason,
                    self.get("custom_permission_hours"),
                    self.from_date,
                ),
                indicator="green",
                title=_("Permission Applied"),
            )
        self._maybe_reverse_half_day(attendance_name)

    def _load_pre_request_attendance_state(self):
        import json

        raw = self.get("custom_pre_request_attendance_state")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_pre_request_attendance_state(self, pre_state):
        import json

        payload = json.dumps(pre_state)
        self.custom_pre_request_attendance_state = payload
        if frappe.get_meta("Attendance Request").has_field("custom_pre_request_attendance_state"):
            frappe.db.set_value(
                "Attendance Request",
                self.name,
                "custom_pre_request_attendance_state",
                payload,
                update_modified=False,
            )

    def _reevaluate_late_lop_cycles(self):
        from hrms_custom.hrms_custom.utils.late_lop_engine import evaluate_cycle, get_current_cycle_dates

        seen_cycles = set()
        current = getdate(self.from_date)
        end = getdate(self.to_date)
        while current <= end:
            cs, ce = get_current_cycle_dates(current)
            if (cs, ce) not in seen_cycles:
                seen_cycles.add((cs, ce))
                evaluate_cycle(self.employee, cs, ce, apply=True)
            current += timedelta(days=1)

    def _maybe_reverse_half_day(self, attendance_name):
        """Model B reversal: flip Half Day -> Present if in-window worked
        hours + permission credit clear the threshold."""
        att_meta = frappe.get_meta("Attendance")
        att_fields = [
            "status",
            "in_time",
            "out_time",
            "custom_absent_due_to_missing_checkout",
            "leave_application",
            "leave_type",
            "half_day_status",
        ]
        for opt in ("custom_late_lop_applied", "custom_late_grace_used"):
            if att_meta.has_field(opt):
                att_fields.append(opt)

        att = frappe.db.get_value(
            "Attendance",
            attendance_name,
            att_fields,
            as_dict=True,
        )
        if not att or att.status != "Half Day":
            return
        if att.get("leave_application"):
            return
        has_approved_time_ar = False
        if att.get("custom_absent_due_to_missing_checkout"):
            has_approved_time_ar = bool(
                frappe.db.exists(
                    "Attendance Request",
                    {
                        "employee": self.employee,
                        "docstatus": 1,
                        "reason": ["in", ["Regularization", "On Duty"]],
                        "from_date": ["<=", self.from_date],
                        "to_date": [">=", self.from_date],
                    },
                )
            )
            if not has_approved_time_ar:
                return
        if not att.in_time or not att.out_time:
            return

        shift_start, shift_end = _get_shift_window(self.employee, self.from_date)
        shift_doc = _get_shift_doc(self.employee, self.from_date)

        threshold = flt(shift_doc.working_hours_threshold_for_half_day)
        if threshold <= 0:
            return

        effective_in = max(get_datetime(att.in_time), shift_start)
        effective_out = min(get_datetime(att.out_time), shift_end)

        in_window_hours = time_diff_in_hours(effective_out, effective_in)
        if in_window_hours < 0:
            in_window_hours = 0.0

        permission_hours = flt(self.get("custom_permission_hours"))
        if permission_hours <= 0 and has_approved_time_ar and "early" in (self.reason or "").lower():
            # When Regularization/On Duty replaced an auto-closed OUT punch, _get_actual_window
            # sees no real OUT checkin (hours=0); derive Early Out credit (capped at 2h) from
            # the regularized out_time instead.
            permission_hours = min(max(flt(time_diff_in_hours(shift_end, effective_out)), 0.0), 2.0)
        effective_hours = in_window_hours + permission_hours

        if effective_hours >= threshold:
            pre_state = self._load_pre_request_attendance_state()
            date_key = str(getdate(self.from_date))
            if date_key not in pre_state:
                pre_state[date_key] = {
                    "name": attendance_name,
                    "status": att.status,
                    "leave_type": att.get("leave_type"),
                    "half_day_status": att.get("half_day_status"),
                    "custom_late_lop_applied": frappe.utils.cint(att.get("custom_late_lop_applied")),
                    "custom_late_grace_used": frappe.utils.cint(att.get("custom_late_grace_used")),
                    "custom_absent_due_to_missing_checkout": frappe.utils.cint(
                        att.get("custom_absent_due_to_missing_checkout")
                    ),
                }
                self._save_pre_request_attendance_state(pre_state)

            reverse_update = {"status": "Present", "leave_type": None, "half_day_status": None}
            if att_meta.has_field("custom_late_lop_applied"):
                reverse_update["custom_late_lop_applied"] = 0
            if att_meta.has_field("custom_late_grace_used"):
                reverse_update["custom_late_grace_used"] = 0
            if att_meta.has_field("custom_absent_due_to_missing_checkout"):
                reverse_update["custom_absent_due_to_missing_checkout"] = 0
            frappe.db.set_value(
                "Attendance",
                attendance_name,
                reverse_update,
                update_modified=True,
            )
            frappe.msgprint(
                _("Attendance for {0} reversed to Present.").format(self.from_date),
                indicator="green",
                title=_("Attendance Reversed"),
            )

    def _remove_attendance_tags(self):
        """Used for 'Tags Existing Attendance' cancel (Permission type)."""
        attendance_meta = frappe.get_meta("Attendance")

        filters = {
            "employee": self.employee,
            "attendance_date": self.from_date,
            "docstatus": ["!=", 2],
        }
        or_filters = []
        if attendance_meta.has_field("custom_attendance_request"):
            or_filters.append(["custom_attendance_request", "=", self.name])
        if attendance_meta.has_field("custom_permission_request"):
            or_filters.append(["custom_permission_request", "=", self.name])
        if attendance_meta.has_field("attendance_request"):
            or_filters.append(["attendance_request", "=", self.name])

        att_fields = ["name", "leave_application"]
        if attendance_meta.has_field("attendance_request"):
            att_fields.append("attendance_request")
        if attendance_meta.has_field("custom_attendance_request"):
            att_fields.append("custom_attendance_request")

        att_rows = frappe.get_all(
            "Attendance",
            filters=filters,
            or_filters=or_filters or None,
            fields=att_fields,
            limit=1,
        )
        attendance_row = att_rows[0] if att_rows else None
        if not attendance_row:
            return
        attendance = attendance_row.name

        update = {
            "custom_permission_hours": 0,
            # late_entry and early_exit are intentionally NOT reset here.
            # Auto Attendance sets those flags based on actual check-in/out
            # times. Cancelling a permission does not change the fact that
            # the employee was late or left early — it only removes the
            # recorded permission grant.
        }

        pre_state = self._load_pre_request_attendance_state()
        snap = pre_state.get(str(getdate(self.from_date)))
        if snap and snap.get("name") == attendance and not attendance_row.get("leave_application"):
            update["status"] = snap.get("status")
            update["leave_type"] = snap.get("leave_type")
            update["half_day_status"] = snap.get("half_day_status")
            if attendance_meta.has_field("custom_late_lop_applied"):
                update["custom_late_lop_applied"] = frappe.utils.cint(snap.get("custom_late_lop_applied"))
            if attendance_meta.has_field("custom_late_grace_used"):
                update["custom_late_grace_used"] = frappe.utils.cint(snap.get("custom_late_grace_used"))
            if (
                "custom_absent_due_to_missing_checkout" in snap
                and attendance_meta.has_field("custom_absent_due_to_missing_checkout")
            ):
                update["custom_absent_due_to_missing_checkout"] = frappe.utils.cint(
                    snap.get("custom_absent_due_to_missing_checkout")
                )

        if attendance_meta.has_field("custom_permission_type"):
            update["custom_permission_type"] = ""

        if attendance_meta.has_field("custom_attendance_request") and attendance_row.get("custom_attendance_request") == self.name:
            update["custom_attendance_request"] = None

        if attendance_meta.has_field("attendance_request") and attendance_row.get("attendance_request") == self.name:
            update["attendance_request"] = None

        if attendance_meta.has_field("custom_permission_request"):
            update["custom_permission_request"] = None

        if attendance_meta.has_field("custom_permission_regularized"):
            update["custom_permission_regularized"] = 0

        frappe.db.set_value(
            "Attendance",
            attendance,
            update,
            update_modified=True,
        )


# ----------------------------------------------------------------------
# module-level helpers
# ----------------------------------------------------------------------

def _get_attendance_behavior(doc):
    reason_type = _get_reason_type_doc(doc)
    if not reason_type:
        return "Creates Attendance"
    return reason_type.attendance_behavior or "Creates Attendance"


def _get_reason_type_doc(doc):
    lookup = doc.reason

    if not lookup:
        return None

    parent = frappe.db.get_value(
        "Attendance Reason",
        lookup,
        "attendance_reason_type",
    )
    if not parent:
        parent = frappe.db.get_value(
            "Attendance Reason Type Detail",
            filters={"reason": lookup},
            fieldname="parent",
        )

    if not parent:
        return None

    reason_type = frappe.get_doc("Attendance Reason Type", parent)
    return reason_type if reason_type.is_active else None


def _validate_reason_allocation(doc):
    reason_type = _get_reason_type_doc(doc)
    if not reason_type:
        return

    allocation = _get_allocation(doc, reason_type.name)
    if not allocation:
        frappe.throw(
            _(
                "No Attendance Reason Allocation found for <b>{0}</b>. "
                "Please contact HR."
            ).format(reason_type.type_name)
        )

    used_days, current_days = _count_period_usage(doc, reason_type, allocation)
    limit = int(flt(allocation.monthly_limit))

    if used_days + current_days > limit:
        frappe.throw(
            _(
                "Monthly limit exceeded for <b>{0}</b>.\n"
                "Limit: {1} days | Already used: {2} days | "
                "This request: {3} days | Total would be: {4} days"
            ).format(
                reason_type.type_name,
                limit,
                used_days,
                current_days,
                used_days + current_days,
            )
        )


def _get_allocation(doc, reason_type_name):
    request_date = getdate(doc.from_date)

    def fetch(extra_filters):
        results = frappe.get_all(
            "Attendance Reason Allocation",
            filters={
                "attendance_reason_type": reason_type_name,
                "company": doc.company,
                "docstatus": 1,
                "effective_from": ["<=", request_date],
                **extra_filters,
            },
            fields=["name", "monthly_limit", "effective_to", "period_start_day"],
            order_by="effective_from desc",
            limit=1,
        )

        if not results:
            return None

        alloc = results[0]

        if alloc.effective_to and getdate(alloc.effective_to) < request_date:
            return None

        return alloc

    alloc = fetch({"applies_to": "Employee", "employee": doc.employee})
    if alloc:
        return alloc

    dept = frappe.db.get_value("Employee", doc.employee, "department")
    if dept:
        alloc = fetch({"applies_to": "Department", "department": dept})
        if alloc:
            return alloc

    return fetch({"applies_to": "Company"})


def _get_period_window(request_date, period_start_day):
    request_date = getdate(request_date)
    day = max(1, min(int(period_start_day or 1), 28))

    def last_day(y, m):
        return calendar.monthrange(y, m)[1]

    def safe_date(y, m, d):
        return date(y, m, min(d, last_day(y, m)))

    current_start = safe_date(request_date.year, request_date.month, day)

    if request_date >= current_start:
        period_start = current_start

        if request_date.month == 12:
            ny, nm = request_date.year + 1, 1
        else:
            ny, nm = request_date.year, request_date.month + 1

        end_d = day - 1 if day > 1 else last_day(ny, nm)
        period_end = safe_date(ny, nm, end_d)
    else:
        if request_date.month == 1:
            py, pm = request_date.year - 1, 12
        else:
            py, pm = request_date.year, request_date.month - 1

        period_start = safe_date(py, pm, day)
        end_d = day - 1 if day > 1 else last_day(
            request_date.year,
            request_date.month,
        )
        period_end = safe_date(request_date.year, request_date.month, end_d)

    return period_start, period_end


def _count_period_usage(doc, reason_type, allocation, include_pending=False):
    period_start_day = int(allocation.get("period_start_day") or 1)
    window_start, window_end = _get_period_window(doc.from_date, period_start_day)

    reasons = frappe.get_all(
        "Attendance Reason",
        filters={"attendance_reason_type": reason_type.name},
        pluck="name",
    )
    legacy_reasons = frappe.get_all(
        "Attendance Reason Type Detail",
        filters={"parent": reason_type.name},
        pluck="reason",
    )
    all_reasons = list(set(reasons + legacy_reasons))

    existing = frappe.get_all(
        "Attendance Request",
        filters={
            "employee": doc.employee,
            "reason": ["in", all_reasons],
            "from_date": ["between", [window_start, window_end]],
            "docstatus": 1,
            "name": ["!=", doc.name],
        },
        fields=["from_date", "to_date"],
    )

    if include_pending:
        pending = frappe.get_all(
            "Attendance Request",
            filters={
                "employee": doc.employee,
                "reason": ["in", all_reasons],
                "from_date": ["between", [window_start, window_end]],
                "docstatus": 0,
                "workflow_state": "Pending Approval",
                "name": ["!=", doc.name],
            },
            fields=["from_date", "to_date"],
        )
        existing.extend(pending)

    total_days = 0
    for req in existing:
        from_d = getdate(req.from_date)
        to_d = getdate(req.to_date)
        total_days += (to_d - from_d).days + 1

    current_days = (getdate(doc.to_date) - getdate(doc.from_date)).days + 1
    return total_days, current_days


def _get_actual_window(employee, permission_date, ptype, raise_if_no_shift=True):
    """Authoritative Late In / Early Out window: From Time, To Time, and
    Hours (clamped to 2) derived from the shift and real Employee Checkin
    data. Used both to populate the Attendance Request fields in validate()
    and (via get_permission_details) for the Desk live-preview call."""
    shift_doc = _get_shift_doc(employee, permission_date, raise_if_missing=raise_if_no_shift)
    if not shift_doc:
        return {
            "from_time": None,
            "to_time": None,
            "hours": 0.0,
            "raw_hours": 0.0,
            "checkin_found": False,
        }
    shift_start = get_datetime(f"{getdate(permission_date)} {shift_doc.start_time}")
    shift_end = get_datetime(f"{getdate(permission_date)} {shift_doc.end_time}")
    if shift_end <= shift_start:
        shift_end = shift_end + timedelta(days=1)

    def clamp_gap(value):
        return min(max(flt(value), 0.0), 2.0)

    def _window_bounds(target_date):
        before_mins = frappe.utils.cint(shift_doc.begin_check_in_before_shift_start_time)
        after_mins = frappe.utils.cint(shift_doc.allow_check_out_after_shift_end_time)
        w_start = shift_start - timedelta(minutes=before_mins) if before_mins > 0 else shift_start - timedelta(hours=4)
        w_end = shift_end + timedelta(minutes=after_mins) if after_mins > 0 else shift_end + timedelta(hours=4)
        return get_datetime_str(w_start), get_datetime_str(w_end), getdate(target_date)

    def _pick_shift_checkin(log_type, order_by, extra_filters=None):
        window_start, window_end, target_d = _window_bounds(permission_date)
        filters = {
            "employee": employee,
            "log_type": log_type,
            "time": ["between", [window_start, window_end]],
        }
        if extra_filters:
            filters.update(extra_filters)
        if frappe.db.has_column("Employee Checkin", "offshift"):
            filters["offshift"] = 0
        candidates = frappe.get_all(
            "Employee Checkin",
            filters=filters,
            fields=["time", "shift_start"],
            order_by=order_by,
        )
        for c in candidates:
            if c.get("shift_start") and getdate(c.shift_start) != target_d:
                continue
            return c
        return None

    ptype_lower = (ptype or "").lower()
    if ptype == "Late In" or re.search(r"\blate\b", ptype_lower):
        grace_minutes = (
            frappe.utils.cint(shift_doc.late_entry_grace_period)
            if frappe.utils.cint(shift_doc.enable_late_entry_marking)
            else 0
        )
        allowed_in_time = shift_start + timedelta(minutes=grace_minutes)

        first_in = _pick_shift_checkin("IN", "time asc")

        if not first_in:
            return {
                "from_time": get_datetime_str(allowed_in_time),
                "to_time": get_datetime_str(allowed_in_time),
                "hours": 0.0,
                "raw_hours": 0.0,
                "checkin_found": False,
            }

        actual_in = get_datetime(first_in.time)
        raw_gap = max(flt(time_diff_in_hours(actual_in, allowed_in_time)), 0.0)
        capped_hours = clamp_gap(raw_gap)
        capped_to_time = allowed_in_time + timedelta(hours=capped_hours)
        return {
            "from_time": get_datetime_str(allowed_in_time),
            "to_time": get_datetime_str(capped_to_time),
            "hours": capped_hours,
            "raw_hours": raw_gap,
            "checkin_found": True,
        }

    if ptype == "Early Out" or re.search(r"\bearly\b", ptype_lower):
        grace_minutes = (
            frappe.utils.cint(shift_doc.early_exit_grace_period)
            if frappe.utils.cint(shift_doc.enable_early_exit_marking)
            else 0
        )
        allowed_out_time = shift_end - timedelta(minutes=grace_minutes)

        last_out = _pick_shift_checkin("OUT", "time desc", {"custom_auto_closed": 0})

        if not last_out:
            return {
                "from_time": get_datetime_str(allowed_out_time),
                "to_time": get_datetime_str(allowed_out_time),
                "hours": 0.0,
                "raw_hours": 0.0,
                "checkin_found": False,
            }

        actual_out = get_datetime(last_out.time)
        raw_gap = max(flt(time_diff_in_hours(allowed_out_time, actual_out)), 0.0)
        capped_hours = clamp_gap(raw_gap)
        capped_from_time = allowed_out_time - timedelta(hours=capped_hours)
        return {
            "from_time": get_datetime_str(capped_from_time),
            "to_time": get_datetime_str(allowed_out_time),
            "hours": capped_hours,
            "raw_hours": raw_gap,
            "checkin_found": True,
        }

    return {
        "from_time": None,
        "to_time": None,
        "hours": 0.0,
        "raw_hours": 0.0,
        "checkin_found": False,
    }


def _get_shift_doc(employee, attendance_date, raise_if_missing=True):
    attendance_date = getdate(attendance_date)

    assignments = frappe.get_all(
        "Shift Assignment",
        filters={
            "employee": employee,
            "docstatus": 1,
            "status": "Active",
            "start_date": ["<=", attendance_date],
        },
        fields=["shift_type", "end_date"],
        order_by="start_date desc",
    )

    active = [
        a for a in assignments
        if not a.end_date or getdate(a.end_date) >= attendance_date
    ]

    if len(active) > 1:
        if not raise_if_missing:
            return None
        frappe.throw(
            _(
                "Employee <b>{0}</b> has multiple overlapping Shift "
                "Assignments active on <b>{1}</b>. Please contact HR to "
                "resolve this before submitting this request."
            ).format(employee, attendance_date)
        )

    shift = active[0].shift_type if active else frappe.db.get_value(
        "Employee", employee, "default_shift"
    )

    if not shift:
        if not raise_if_missing:
            return None
        frappe.throw(
            _(
                "No Shift Assignment or Default Shift found for employee <b>{0}</b>. "
                "Please assign a shift before submitting this request."
            ).format(employee)
        )

    return frappe.get_doc("Shift Type", shift)


def _get_shift_window(employee, attendance_date):
    sd = _get_shift_doc(employee, attendance_date)
    start = get_datetime(f"{attendance_date} {sd.start_time}")
    end = get_datetime(f"{attendance_date} {sd.end_time}")

    if end <= start:
        end = end + timedelta(days=1)

    return start, end


@frappe.whitelist()
def get_permission_details(employee, permission_date, permission_type):
    from hrms_custom.api.attendance_report import is_authorized_attendance_viewer

    if not is_authorized_attendance_viewer(employee):
        frappe.throw(_("Not permitted to view attendance details for this employee."), frappe.PermissionError)

    window = _get_actual_window(employee, permission_date, permission_type)
    shift_start, shift_end = _get_shift_window(employee, permission_date)

    message = None
    if not window["checkin_found"]:
        message = _(
            "No check-in recorded yet — available hours will be calculated "
            "once the day's check-in data arrives."
        )
    elif window["raw_hours"] > 2:
        message = _(
            "Actual gap is {0} hours — permission will be capped at the "
            "2-hour limit."
        ).format(round(window["raw_hours"], 2))

    return {
        "permission_from_time": window["from_time"],
        "permission_to_time": window["to_time"],
        "permission_hours": round(flt(window["hours"]), 2),
        "shift_start": shift_start.strftime("%H:%M:%S"),
        "shift_end": shift_end.strftime("%H:%M:%S"),
        "message": message,
    }


@frappe.whitelist()
def get_attendance_request_checkins(employee, from_date, to_date=None):
    """Return all Employee Checkin punches for (employee, from_date..to_date) in chronological order."""
    from hrms_custom.api.attendance_report import is_authorized_attendance_viewer

    if not employee or not from_date:
        return []
    if not is_authorized_attendance_viewer(employee):
        frappe.throw(_("Not permitted to view check-ins for this employee."), frappe.PermissionError)
    end_date = to_date or from_date
    start_d = getdate(from_date)
    end_d = getdate(end_date)
    query_end_dt = f"{end_d} 23:59:59"
    shift_doc = _get_shift_doc(employee, end_d, raise_if_missing=False)
    if shift_doc:
        s_start = get_datetime(f"{end_d} {shift_doc.start_time}")
        s_end = get_datetime(f"{end_d} {shift_doc.end_time}")
        if s_end <= s_start:
            s_end = s_end + timedelta(days=1)
            after_mins = frappe.utils.cint(shift_doc.allow_check_out_after_shift_end_time)
            ext_end = s_end + timedelta(minutes=after_mins if after_mins > 0 else 240)
            query_end_dt = get_datetime_str(ext_end)
    rows = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": employee,
            "time": ["between", [f"{start_d} 00:00:00", query_end_dt]],
        },
        fields=["name", "log_type", "time", "custom_auto_closed", "device_id", "shift_start"],
        order_by="time asc, creation asc",
    )
    out = []
    for r in rows:
        if r.get("shift_start"):
            sd = getdate(r.shift_start)
            if sd < start_d or sd > end_d:
                continue
        elif getdate(r.time) > end_d and r.log_type == "IN":
            continue
        out.append({
            "name": r.name,
            "log_type": r.log_type,
            "time": get_datetime_str(r.time),
            "custom_auto_closed": frappe.utils.cint(r.custom_auto_closed),
            "device_id": r.device_id,
        })
    return out


def _get_permission_reason_names():
    if not frappe.db.exists("DocType", "Attendance Reason Type"):
        return []
    perm_types = frappe.get_all(
        "Attendance Reason Type",
        filters={"attendance_behavior": "Tags Existing Attendance", "is_active": 1, "docstatus": ["<", 2]},
        pluck="name",
    )
    if not perm_types:
        return []
    reasons = frappe.get_all(
        "Attendance Reason",
        filters={"attendance_reason_type": ["in", perm_types], "is_active": 1},
        pluck="name",
    )
    legacy_reasons = frappe.get_all(
        "Attendance Reason Type Detail",
        filters={"parent": ["in", perm_types]},
        pluck="reason",
    )
    return list(set(reasons + legacy_reasons))


def sync_approved_permission_to_attendance(doc, method=None):
    """Attendance.on_submit hook: link any pre-approved Permission Attendance Request."""
    if not doc or doc.docstatus != 1:
        return
    sync_approved_permission_for_employee_date(
        doc.employee,
        doc.attendance_date,
        attendance_doc=doc,
    )


def sync_approved_permission_for_employee_date(employee, attendance_date, attendance_doc=None):
    """Tag an existing submitted Present/Half Day Attendance with an approved
    Permission request (Late In / Early Out), recomputing permission hours from
    actual check-in/out data and running Half Day reversal if applicable."""
    if not employee or not attendance_date:
        return

    att_date = getdate(attendance_date)
    if attendance_doc is not None:
        att = attendance_doc
    else:
        att = frappe.db.get_value(
            "Attendance",
            {"employee": employee, "attendance_date": att_date, "docstatus": 1},
            [
                "name",
                "docstatus",
                "status",
                "custom_permission_regularized",
                "custom_permission_request",
                "custom_permission_hours",
            ],
            as_dict=True,
        )

    if not att or getattr(att, "docstatus", None) != 1:
        return
    if getattr(att, "status", None) not in ("Present", "Half Day"):
        if getattr(att, "status", None) == "Absent":
            frappe.logger("hrms_custom").info(
                f"Skipped applying pre-approved Permission for {employee} on {att_date}: Attendance {att.name} is Absent."
            )
        return

    perm_reasons = _get_permission_reason_names()
    if not perm_reasons:
        return

    ar_rows = frappe.get_all(
        "Attendance Request",
        filters={
            "employee": employee,
            "docstatus": 1,
            "reason": ["in", perm_reasons],
            "from_date": ["<=", att_date],
            "to_date": [">=", att_date],
        },
        fields=["name"],
        order_by="creation desc",
        limit=1,
    )
    if not ar_rows:
        return

    ar_doc = frappe.get_doc("Attendance Request", ar_rows[0].name)
    window = _get_actual_window(
        ar_doc.employee, ar_doc.from_date, ar_doc.reason, raise_if_no_shift=False
    )
    if window["checkin_found"] and (
        not ar_doc.get("custom_permission_from_time")
        or flt(ar_doc.get("custom_permission_hours")) != flt(window["hours"])
    ):
        ar_updates = {
            "custom_permission_from_time": window["from_time"],
            "custom_permission_to_time": window["to_time"],
            "custom_permission_hours": window["hours"],
        }
        frappe.db.set_value("Attendance Request", ar_doc.name, ar_updates, update_modified=False)
        for k, v in ar_updates.items():
            ar_doc.set(k, v)

    already_tagged = (
        frappe.utils.cint(att.get("custom_permission_regularized")) == 1
        and att.get("custom_permission_request") == ar_doc.name
        and flt(att.get("custom_permission_hours")) == flt(ar_doc.get("custom_permission_hours"))
    )
    if already_tagged:
        return

    from hrms_custom.hrms_custom.utils.attendance_lock import bypass_attendance_lock_for_approval

    with bypass_attendance_lock_for_approval():
        ar_doc._apply_permission_tags_to_attendance(att.name, notify=False)


def sync_permission_window_from_checkin(doc, method=None):
    """Employee Checkin.after_insert hook: backfill permission window/hours on
    pre-applied or pre-approved Permission requests once punches arrive."""
    if not doc or frappe.utils.cint(doc.get("custom_auto_closed")) == 1:
        return
    if not doc.get("employee") or not doc.get("time"):
        return

    perm_reasons = _get_permission_reason_names()
    if not perm_reasons:
        return

    ck_date = getdate(doc.time)
    candidate_dates = [ck_date - timedelta(days=1), ck_date, ck_date + timedelta(days=1)]

    ar_rows = frappe.get_all(
        "Attendance Request",
        filters={
            "employee": doc.employee,
            "reason": ["in", perm_reasons],
            "from_date": ["in", candidate_dates],
            "docstatus": ["in", [0, 1]],
        },
        fields=[
            "name",
            "employee",
            "reason",
            "from_date",
            "docstatus",
            "workflow_state",
            "custom_permission_from_time",
            "custom_permission_hours",
        ],
    )
    if not ar_rows:
        return

    log_type = (doc.get("log_type") or "").upper()
    for ar in ar_rows:
        if ar.docstatus == 0 and (ar.workflow_state or "") in ("Rejected", "Cancelled"):
            continue
        reason_lower = (ar.reason or "").lower()
        if log_type == "IN" and "late" not in reason_lower:
            continue
        if log_type == "OUT" and "early" not in reason_lower:
            continue

        window = _get_actual_window(ar.employee, ar.from_date, ar.reason, raise_if_no_shift=False)
        if not window["checkin_found"]:
            continue

        if not ar.get("custom_permission_from_time") or flt(ar.get("custom_permission_hours")) != flt(window["hours"]):
            frappe.db.set_value(
                "Attendance Request",
                ar.name,
                {
                    "custom_permission_from_time": window["from_time"],
                    "custom_permission_to_time": window["to_time"],
                    "custom_permission_hours": window["hours"],
                },
                update_modified=False,
            )

        if ar.docstatus == 1:
            sync_approved_permission_for_employee_date(ar.employee, ar.from_date)
