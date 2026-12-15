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

    def _process(self, logs):
        super()._process(logs)
        if not logs:
            return
        from hrms_custom.hrms_custom.utils.late_lop_engine import (
            evaluate_cycle,
            get_current_cycle_dates,
        )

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
