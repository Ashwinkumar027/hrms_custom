import frappe
from frappe.utils import add_months, cint, get_datetime, getdate, nowdate

from hrms_custom.hrms_custom.utils.late_lop_processor import LOP_LEAVE_TYPE, _get_shift_config


def get_current_cycle_dates(reference_date=None):
    """Return (cycle_start, cycle_end) for the 26th-to-25th payroll cycle containing reference_date."""
    today = getdate(reference_date or nowdate())
    start = today.replace(day=26) if today.day >= 26 else add_months(today, -1).replace(day=26)
    end = add_months(start, 1).replace(day=25)
    return start, end


def evaluate_cycle(employee, cycle_start, cycle_end, apply=False):
    """Evaluate late LOP for one employee over a payroll cycle [cycle_start, cycle_end].

    Returns a list of per-row decision dicts. Writes only when apply=True via
    frappe.db.set_value(..., update_modified=False); never commits.
    """
    start_date = getdate(cycle_start)
    end_date = getdate(cycle_end)

    if apply:
        # Serialize concurrent cycle writers (e.g. hourly auto-attendance and force_absent)
        # on this employee's Attendance rows in the cycle.
        frappe.db.sql(
            """SELECT name FROM `tabAttendance`
               WHERE employee = %s AND docstatus = 1 AND attendance_date BETWEEN %s AND %s
               FOR UPDATE""",
            (employee, start_date, end_date),
        )

    rows = frappe.get_all(
        "Attendance",
        filters={
            "employee": employee,
            "docstatus": 1,
            "status": ["in", ["Present", "Half Day"]],
            "attendance_date": ["between", [start_date, end_date]],
        },
        fields=[
            "name",
            "attendance_date",
            "status",
            "leave_type",
            "half_day_status",
            "leave_application",
            "shift",
            "in_time",
            "custom_permission_regularized",
            "custom_late_lop_applied",
            "custom_late_grace_used",
            "custom_absent_due_to_missing_checkout",
        ],
        order_by="attendance_date asc, name asc",
    )

    if not rows:
        return []

    approved_requests = frappe.get_all(
        "Attendance Request",
        filters={
            "employee": employee,
            "docstatus": 1,
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date],
        },
        fields=["from_date", "to_date"],
    )

    shift_enabled_cache = {}
    balances = {}
    results = []

    for att in rows:
        att_date = getdate(att.attendance_date)
        shift_cfg = _get_shift_config(att.shift, employee, att_date)
        if not shift_cfg:
            continue

        resolved_shift = shift_cfg.resolved_shift_name
        if resolved_shift not in shift_enabled_cache:
            shift_enabled_cache[resolved_shift] = cint(
                frappe.db.get_value("Shift Type", resolved_shift, "enable_late_entry_marking")
            )
        if not shift_enabled_cache[resolved_shift]:
            continue

        old_status = att.status
        old_leave_type = att.leave_type or None
        old_half_day_status = att.half_day_status or None
        old_lop = cint(att.custom_late_lop_applied)
        old_grace = cint(att.custom_late_grace_used)

        is_covered_by_request = any(
            getdate(req.from_date) <= att_date <= getdate(req.to_date)
            for req in approved_requests
        )
        is_excused = bool(
            is_covered_by_request
            or cint(att.custom_permission_regularized)
        )

        minutes_late = _compute_minutes_late(att, shift_cfg)

        if att.leave_application:
            new_status = old_status
            new_leave_type = old_leave_type
            new_half_day_status = old_half_day_status
            new_lop = old_lop
            new_grace = old_grace
            reason = "Skipped: attendance has leave application"
        elif cint(att.custom_absent_due_to_missing_checkout):
            new_status = old_status
            new_leave_type = old_leave_type
            new_half_day_status = old_half_day_status
            new_lop = 0
            new_grace = 0
            reason = "Skipped: missing checkout Half Day LOP"
        elif is_excused:
            if old_lop == 1:
                new_status = "Present"
                new_leave_type = None
                new_half_day_status = None
                new_lop = 0
                new_grace = 0
                reason = "Reversed: excused by permission or attendance request"
            else:
                new_status = old_status
                new_leave_type = old_leave_type
                new_half_day_status = old_half_day_status
                new_lop = old_lop
                new_grace = 0
                reason = "Excused: permission or attendance request"
        elif old_status == "Half Day" and old_lop == 0:
            new_status = "Half Day"
            new_leave_type = old_leave_type or LOP_LEAVE_TYPE
            new_half_day_status = old_half_day_status
            new_lop = 0
            new_grace = 0
            reason = "Half Day from working hours: Loss of Pay"
        else:
            if minutes_late is None:
                continue

            if minutes_late <= shift_cfg.grace_period:
                new_status = "Present"
                new_leave_type = None
                new_half_day_status = None
                new_lop = 0
                new_grace = 0
                reason = "Reversed: on time" if old_lop == 1 else "On time within grace period"
            elif minutes_late > shift_cfg.grace_time_limit:
                new_status = "Half Day"
                new_leave_type = LOP_LEAVE_TYPE
                new_half_day_status = "Absent"
                new_lop = 1
                new_grace = 0
                reason = "Late beyond grace time limit: Half Day LOP"
            else:
                if resolved_shift not in balances:
                    balances[resolved_shift] = shift_cfg.grace_days

                if balances[resolved_shift] > 0:
                    balances[resolved_shift] -= 1
                    new_status = "Present"
                    new_leave_type = None
                    new_half_day_status = None
                    new_lop = 0
                    new_grace = 1
                    reason = "Late within limit: grace day used"
                else:
                    new_status = "Half Day"
                    new_leave_type = LOP_LEAVE_TYPE
                    new_half_day_status = "Absent"
                    new_lop = 1
                    new_grace = 0
                    reason = "Late within limit, grace days exhausted: Half Day LOP"

        changed = (
            old_status,
            old_leave_type,
            old_half_day_status,
            old_lop,
            old_grace,
        ) != (
            new_status,
            new_leave_type,
            new_half_day_status,
            new_lop,
            new_grace,
        )

        if apply and changed:
            frappe.db.set_value(
                "Attendance",
                att.name,
                {
                    "status": new_status,
                    "leave_type": new_leave_type,
                    "half_day_status": new_half_day_status,
                    "custom_late_lop_applied": new_lop,
                    "custom_late_grace_used": new_grace,
                },
                update_modified=False,
            )

        results.append(
            {
                "attendance": att.name,
                "date": att_date,
                "old_status": old_status,
                "new_status": new_status,
                "old_leave_type": old_leave_type,
                "new_leave_type": new_leave_type,
                "old_half_day_status": old_half_day_status,
                "new_half_day_status": new_half_day_status,
                "old_late_lop_applied": old_lop,
                "new_late_lop_applied": new_lop,
                "old_late_grace_used": old_grace,
                "new_late_grace_used": new_grace,
                "minutes_late": minutes_late,
                "changed": changed,
                "reason": reason,
            }
        )

    return results


def _compute_minutes_late(att, shift_cfg):
    if not att.in_time or not shift_cfg.start_time:
        return None
    att_date = getdate(att.attendance_date)
    shift_start_dt = get_datetime(f"{att_date} {shift_cfg.start_time}")
    in_time_dt = get_datetime(att.in_time)
    return (in_time_dt - shift_start_dt).total_seconds() / 60.0
