from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, getdate

from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift, get_shift_details
from hrms.hr.doctype.shift_type.shift_type import ShiftType


class CustomShiftType(ShiftType):
    def validate(self):
        super().validate()
        self.validate_grace_day_configuration()

    def validate_grace_day_configuration(self):
        if not self.enable_late_entry_marking:
            return

        grace_days = cint(self.custom_late_entry_grace_days)
        if grace_days <= 0:
            return

        grace_period = cint(self.late_entry_grace_period)
        # Empty Int fields are stored as 0 in Frappe (effective value is 0 when None)
        time_limit = cint(self.custom_late_entry_grace_day_time_limit)

        if time_limit <= grace_period:
            msg = _(
                "Shift Type '{0}' has Late Entry Grace Days set to {1}, but Late Entry Grace Day Time Limit "
                "({2} min) is less than or equal to Late Entry Grace Period ({3} min). "
                "Grace days will never be used because every late arrival beyond the grace period is marked "
                "as a Half Day. The time limit must be greater than the grace period for grace days to work."
            ).format(
                self.name or _("New Shift Type"),
                self.custom_late_entry_grace_days,
                self.custom_late_entry_grace_day_time_limit if self.custom_late_entry_grace_day_time_limit is not None else 0,
                self.late_entry_grace_period if self.late_entry_grace_period is not None else 0,
            )
            frappe.msgprint(
                msg,
                indicator="orange",
                title=_("Late Entry Grace Configuration Warning"),
            )

    def get_start_and_end_dates(self, employee):
        """Returns start and end dates for checking attendance and marking absent
        return: start date = max of `process_attendance_after` and DOJ
        return: end date = the most recently *fully closed* shift occurrence.

        Stock HRMS instead resolves the occurrence one day before that (see
        the removed `- timedelta(days=1)` below), holding each day's Absent
        marking back until the following day's shift has also closed.
        `last_sync_of_checkin` is only ever advanced past a shift's actual
        end once that end has passed, so resolving directly against it here
        keeps that safety floor while dropping the extra day of delay.
        """
        date_of_joining, relieving_date, employee_creation = frappe.get_cached_value(
            "Employee", employee, ["date_of_joining", "relieving_date", "creation"]
        )

        if not date_of_joining:
            date_of_joining = employee_creation.date()

        start_date = max(getdate(self.process_attendance_after), date_of_joining)
        end_date = None

        last_sync_dt = get_datetime(self.last_sync_of_checkin)
        shift_details = get_shift_details(self.name, last_sync_dt)
        if shift_details:
            if shift_details.actual_end <= last_sync_dt:
                last_shift_time = shift_details.actual_end
            else:
                last_shift_time = shift_details.actual_start - timedelta(seconds=1)
        else:
            last_shift_time = last_sync_dt

        # last_shift_time must point to an occurrence whose actual_end <= last_sync_of_checkin.
        prev_shift = get_employee_shift(employee, last_shift_time, True, "reverse")
        if prev_shift and prev_shift.shift_type.name == self.name and prev_shift.actual_end <= last_sync_dt:
            end_date = (
                min(prev_shift.start_datetime.date(), relieving_date)
                if relieving_date
                else prev_shift.start_datetime.date()
            )
        else:
            # no closed shift found
            return None, None
        return start_date, end_date

    def _ensure_auto_closed_checkouts(self, logs):
        """Auto-close open post-cutoff IN punches before super()._process(logs) runs
        so Auto Attendance never creates Absent/Present before auto_close runs."""
        if not logs or frappe.db.get_single_value("HR Settings", "custom_disable_checkout_window_guard"):
            return logs

        from hrms_custom.tasks.auto_close_stale_checkins import _close_if_window_passed

        groups = {}
        for log in logs:
            emp = log.get("employee")
            log_time = log.get("time")
            log_type = log.get("log_type")
            if not emp or not log_time or log_type not in ("IN", "OUT"):
                continue
            shift_key = log.get("shift_start") or getdate(log_time)
            groups.setdefault((emp, shift_key), []).append(log)

        added = []
        for (_emp, _shift_key), group_logs in groups.items():
            has_out = any(g.get("log_type") == "OUT" for g in group_logs)
            if has_out:
                continue
            real_ins = [
                g for g in group_logs
                if g.get("log_type") == "IN" and not cint(g.get("custom_auto_closed"))
            ]
            if not real_ins:
                continue
            latest_in = max(real_ins, key=lambda g: get_datetime(g.get("time")))
            if not latest_in.get("shift"):
                latest_in = frappe._dict(latest_in)
                latest_in["shift"] = self.name
            out_doc = _close_if_window_passed(latest_in, commit=False)
            if out_doc and not out_doc.get("attendance"):
                added.append(
                    frappe._dict(
                        {
                            "name": out_doc.name,
                            "employee": out_doc.employee,
                            "log_type": out_doc.log_type,
                            "time": get_datetime(out_doc.time),
                            "shift": out_doc.shift or self.name,
                            "shift_start": out_doc.shift_start or latest_in.get("shift_start"),
                            "shift_end": out_doc.shift_end or latest_in.get("shift_end"),
                            "shift_actual_start": out_doc.shift_actual_start or latest_in.get("shift_actual_start"),
                            "shift_actual_end": out_doc.shift_actual_end or latest_in.get("shift_actual_end"),
                            "device_id": out_doc.device_id,
                            "overtime_type": latest_in.get("overtime_type"),
                        }
                    )
                )

        if not added:
            return logs

        combined = list(logs) + added
        combined.sort(
            key=lambda x: (
                x.get("employee") or "",
                get_datetime(x.get("time")) if x.get("time") else get_datetime("1900-01-01"),
            )
        )
        return combined

    def _process(self, logs):
        logs = self._ensure_auto_closed_checkouts(logs)
        super()._process(logs)
        if not logs:
            return
        from hrms_custom.hrms_custom.utils.force_absent_missing_checkout import (
            reconcile_missing_checkout_for_employee_date,
        )
        from hrms_custom.overrides.attendance_request import (
            sync_approved_permission_for_employee_date,
        )
        from hrms_custom.hrms_custom.utils.late_lop_engine import (
            evaluate_cycle,
            get_current_cycle_dates,
        )

        emp_dates = sorted({
            (log.get("employee"), getdate(log.get("shift_start") or log.get("time")))
            for log in logs
            if log.get("employee")
        })
        for emp, att_date in emp_dates:
            reconcile_missing_checkout_for_employee_date(emp, att_date, commit=False)
            self._preserve_half_day_leave_with_checkin(emp, att_date)
            sync_approved_permission_for_employee_date(emp, att_date)
        if not frappe.flags.in_test:
            frappe.db.commit()

        emp_cycles = sorted({
            (log.get("employee"), *get_current_cycle_dates(getdate(log.get("shift_start") or log.get("time"))))
            for log in logs
            if log.get("employee")
        })
        for idx, (emp, cycle_start, cycle_end) in enumerate(emp_cycles):
            sp = f"late_lop_emp_{idx}"
            frappe.db.savepoint(sp)
            try:
                evaluate_cycle(emp, cycle_start, cycle_end, apply=True)
                frappe.db.commit()
            except Exception as exc:
                is_deadlock = isinstance(exc, frappe.QueryDeadlockError) or (
                    bool(getattr(exc, "args", None)) and exc.args[0] == 1213
                )
                if is_deadlock:
                    frappe.db.rollback()
                else:
                    frappe.db.rollback(save_point=sp)
                frappe.log_error(
                    title=f"[LateLOPEngine] Auto attendance evaluation failed for {emp}",
                    message=frappe.get_traceback(),
                )
                # frappe.log_error does not call commit, but tabError Log uses ENGINE=MyISAM
                # (non-transactional), so the Error Log row is already persisted; this commit
                # ends the transaction so any InnoDB row locks still held after ROLLBACK TO
                # SAVEPOINT are released. The lock release is NOT proven.
                frappe.db.commit()

    def _preserve_half_day_leave_with_checkin(self, employee, attendance_date):
        """If an employee has an approved Half-Day Leave and at least one real IN punch
        on that date (even if OUT was missed/auto-closed), keep Status for Other Half = Present."""
        att = frappe.db.get_value(
            "Attendance",
            {
                "employee": employee,
                "attendance_date": attendance_date,
                "docstatus": 1,
                "status": "Half Day",
                "half_day_status": "Absent",
            },
            ["name", "leave_application"],
            as_dict=True,
        )
        if not att or not att.leave_application:
            return
        la = frappe.db.get_value(
            "Leave Application",
            att.leave_application,
            ["docstatus", "status"],
            as_dict=True,
        )
        if not (la and la.docstatus == 1 and la.status == "Approved"):
            return
        has_real_in = bool(
            frappe.db.exists(
                "Employee Checkin",
                {
                    "employee": employee,
                    "log_type": "IN",
                    "custom_auto_closed": 0,
                    "time": ["between", [f"{attendance_date} 00:00:00", f"{attendance_date} 23:59:59"]],
                },
            )
        )
        if not has_real_in:
            return
        att_meta = frappe.get_meta("Attendance")
        update = {"half_day_status": "Present"}
        if att_meta.has_field("custom_absent_due_to_missing_checkout"):
            update["custom_absent_due_to_missing_checkout"] = 0
        if att_meta.has_field("custom_late_lop_applied"):
            update["custom_late_lop_applied"] = 0
        frappe.db.set_value("Attendance", att.name, update, update_modified=True)
