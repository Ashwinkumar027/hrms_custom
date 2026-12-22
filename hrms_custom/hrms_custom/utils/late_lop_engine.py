from datetime import timedelta
import frappe
from frappe.utils import add_months, cint, get_datetime, getdate, nowdate

from erpnext.setup.doctype.employee.employee import get_holiday_list_for_employee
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
    frappe.db.set_value(..., update_modified=True); caller commits.
    """
    start_date = getdate(cycle_start)
    end_date = getdate(cycle_end)

    if apply:
        # Serialize concurrent cycle writers (e.g. hourly auto-attendance and force_absent)
        # on this employee's Attendance rows in the cycle.
        frappe.db.sql(
            """SELECT name FROM `tabAttendance`
               WHERE employee = %s AND docstatus = 1 AND attendance_date BETWEEN %s AND %s
               ORDER BY attendance_date asc, name asc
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

    approved_regularizations = frappe.get_all(
        "Attendance Request",
        filters={
            "employee": employee,
            "docstatus": 1,
            "reason": "Regularization",
            "half_day": 0,
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date],
        },
        fields=["from_date", "to_date"],
    )

    on_duty_requests = get_approved_on_duty_requests(employee, start_date, end_date)

    shift_enabled_cache = {}
    shift_hl_cache = {}
    hl_dates_cache = {}
    emp_hl = get_holiday_list_for_employee(employee, raise_exception=False)
    balances = {}
    results = []

    for att in rows:
        att_date = getdate(att.attendance_date)
        shift_cfg = _get_shift_config(att.shift, employee, att_date)
        if not shift_cfg:
            continue

        resolved_shift = shift_cfg.resolved_shift_name
        if resolved_shift not in shift_enabled_cache:
            st_meta = frappe.db.get_value(
                "Shift Type",
                resolved_shift,
                ["enable_late_entry_marking", "holiday_list"],
                as_dict=True,
            ) or {}
            shift_enabled_cache[resolved_shift] = cint(st_meta.get("enable_late_entry_marking"))
            shift_hl_cache[resolved_shift] = st_meta.get("holiday_list")
        if not shift_enabled_cache[resolved_shift]:
            continue

        effective_hl = shift_hl_cache.get(resolved_shift) or emp_hl
        is_hol_day = False
        if effective_hl:
            if effective_hl not in hl_dates_cache:
                hl_dates_cache[effective_hl] = set(
                    frappe.get_all(
                        "Holiday",
                        filters={"parent": effective_hl},
                        pluck="holiday_date",
                    )
                )
            is_hol_day = att_date in hl_dates_cache[effective_hl]

        old_status = att.status
        old_leave_type = att.leave_type or None
        old_half_day_status = att.half_day_status or None
        old_lop = cint(att.custom_late_lop_applied)
        old_grace = cint(att.custom_late_grace_used)

        is_covered_by_full_day_reg = any(
            getdate(req.from_date) <= att_date <= getdate(req.to_date)
            for req in approved_regularizations
        )
        # Legacy pre-bc642ba full-day On Duty requests have no From/To Time; keep them excused.
        is_covered_by_legacy_on_duty = any(
            not cint(req.get("half_day"))
            and (not req.get("custom_from_time") or not req.get("custom_to_time"))
            and getdate(req.from_date) <= att_date <= getdate(req.to_date)
            for req in on_duty_requests
        )
        is_excused = bool(
            is_covered_by_full_day_reg
            or is_covered_by_legacy_on_duty
            or cint(att.custom_permission_regularized)
        )

        minutes_late = _compute_minutes_late(att, shift_cfg, on_duty_requests)

        if is_hol_day:
            if old_lop == 1:
                new_status = "Present"
                new_leave_type = None
                new_half_day_status = None
            else:
                new_status = old_status
                new_leave_type = old_leave_type
                new_half_day_status = old_half_day_status
            new_lop = 0
            new_grace = 0
            reason = "Skipped: holiday or weekly off"
        elif att.leave_application:
            new_status = old_status
            new_leave_type = old_leave_type
            new_half_day_status = old_half_day_status
            new_lop = old_lop
            new_grace = old_grace
            reason = "Skipped: attendance has leave application"
        elif cint(att.custom_absent_due_to_missing_checkout) and old_status == "Half Day":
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

            # HR rule confirmed in writing 3 Dec 2026: on time before G minutes, grace day from G to L minutes, Half Day Loss of Pay from L minutes
            if minutes_late < shift_cfg.grace_period:
                new_status = "Present"
                new_leave_type = None
                new_half_day_status = None
                new_lop = 0
                new_grace = 0
                reason = "Reversed: on time" if old_lop == 1 else "On time within grace period"
            elif minutes_late >= shift_cfg.grace_time_limit:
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
                update_modified=True,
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


def get_approved_on_duty_requests(employee, start_date, end_date):
    """Return submitted On Duty Attendance Requests overlapping [start_date, end_date]."""
    return frappe.get_all(
        "Attendance Request",
        filters={
            "employee": employee,
            "docstatus": 1,
            "reason": "On Duty",
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date],
        },
        fields=["from_date", "to_date", "half_day", "custom_from_time", "custom_to_time"],
    )


def _compute_minutes_late(att, shift_cfg, on_duty_requests=None):
    if not att.in_time or shift_cfg.start_time is None:
        return None
    att_date = getdate(att.attendance_date)
    shift_start_dt = get_datetime(f"{att_date} {shift_cfg.start_time}")
    in_time_dt = get_datetime(att.in_time)

    if on_duty_requests:
        for req in on_duty_requests:
            if (
                req.get("custom_from_time")
                and req.get("custom_to_time")
                and getdate(req.from_date) <= att_date <= getdate(req.to_date)
            ):
                od_from = get_datetime(f"{att_date} {req.custom_from_time}")
                od_to = get_datetime(f"{att_date} {req.custom_to_time}")
                if od_to <= od_from:
                    od_to = od_to + timedelta(days=1)
                if od_to >= in_time_dt - timedelta(minutes=15) and od_from < in_time_dt:
                    in_time_dt = od_from

    return (in_time_dt - shift_start_dt).total_seconds() / 60.0


def rejudge_cycle_report(cycle_start="2026-10-26", cycle_end="2026-11-25", apply=False):
    """Run evaluate_cycle across all employees with Attendance in [cycle_start, cycle_end].

    Includes leavers for the days they worked. Excludes rows with leave_application
    from deduction counts (rows with leave_application keep custom_late_lop_applied=1
    after R1). Never commits.
    """
    start_date = getdate(cycle_start)
    end_date = getdate(cycle_end)

    att_rows = frappe.get_all(
        "Attendance",
        filters={
            "docstatus": 1,
            "status": ["in", ["Present", "Half Day"]],
            "attendance_date": ["between", [start_date, end_date]],
        },
        fields=["name", "employee", "leave_application"],
    )

    if not att_rows:
        return {
            "cycle_start": start_date,
            "cycle_end": end_date,
            "apply": bool(apply),
            "employees": [],
            "totals": {
                "employees": 0,
                "changed_rows": 0,
                "old_lop_half_days": 0.0,
                "new_lop_half_days": 0.0,
                "delta_lop_half_days": 0.0,
            },
        }

    leave_att_names = {r.name for r in att_rows if r.get("leave_application")}
    emp_ids = sorted({r.employee for r in att_rows if r.get("employee")})

    emp_meta = {
        e.name: e
        for e in frappe.get_all(
            "Employee",
            filters={"name": ["in", emp_ids]},
            fields=["name", "employee_name", "status", "relieving_date"],
        )
    }
    lwp_types = {
        lt.lower()
        for lt in (frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name") or [LOP_LEAVE_TYPE])
        if lt
    }

    employees_out = []
    total_changed = 0
    total_old_lop = 0.0
    total_new_lop = 0.0

    for emp_id in emp_ids:
        all_decisions = evaluate_cycle(emp_id, start_date, end_date, apply=apply)
        non_leave_rows = [r for r in all_decisions if r["attendance"] not in leave_att_names]
        if not non_leave_rows:
            continue

        meta = emp_meta.get(emp_id) or frappe._dict()
        changed_rows = sum(1 for r in non_leave_rows if r["changed"])
        grace_days_used = sum(1 for r in non_leave_rows if r["new_late_grace_used"] == 1)
        old_lop_half_days = 0.5 * sum(
            1
            for r in non_leave_rows
            if r["old_status"] == "Half Day" and (r["old_leave_type"] or "").lower() in lwp_types
        )
        new_lop_half_days = 0.5 * sum(
            1
            for r in non_leave_rows
            if r["new_status"] == "Half Day" and (r["new_leave_type"] or "").lower() in lwp_types
        )
        delta_lop_half_days = new_lop_half_days - old_lop_half_days

        total_changed += changed_rows
        total_old_lop += old_lop_half_days
        total_new_lop += new_lop_half_days

        employees_out.append(
            {
                "employee": emp_id,
                "employee_name": meta.get("employee_name"),
                "status": meta.get("status"),
                "relieving_date": meta.get("relieving_date"),
                "evaluated_rows": len(non_leave_rows),
                "changed_rows": changed_rows,
                "grace_days_used": grace_days_used,
                "old_lop_half_days": old_lop_half_days,
                "new_lop_half_days": new_lop_half_days,
                "delta_lop_half_days": delta_lop_half_days,
                "rows": non_leave_rows,
            }
        )

    return {
        "cycle_start": start_date,
        "cycle_end": end_date,
        "apply": bool(apply),
        "employees": employees_out,
        "totals": {
            "employees": len(employees_out),
            "changed_rows": total_changed,
            "old_lop_half_days": total_old_lop,
            "new_lop_half_days": total_new_lop,
            "delta_lop_half_days": total_new_lop - total_old_lop,
        },
    }
