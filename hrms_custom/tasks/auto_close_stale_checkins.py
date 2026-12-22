from datetime import time as dt_time

import frappe
from frappe.utils import get_datetime, add_to_date, getdate, now_datetime, get_time


def compute_shift_checkout_cutoff(in_time, shift_doc, shift_start=None, shift_actual_end=None):
    """Compute exact checkout cutoff datetime for an IN punch, handling 00:00 and night shifts."""
    if shift_actual_end:
        return get_datetime(shift_actual_end)

    base_date = getdate(shift_start or in_time)
    if not shift_start and shift_doc.start_time is not None and shift_doc.end_time is not None:
        in_t = get_time(in_time)
        st_t = get_time(shift_doc.start_time)
        end_t = get_time(shift_doc.end_time)
        if in_t >= dt_time(18, 0) and st_t <= dt_time(4, 0) and end_t > st_t:
            base_date = add_to_date(base_date, days=1)
        elif end_t <= st_t and in_t < end_t:
            base_date = add_to_date(base_date, days=-1)

    shift_start_dt = get_datetime(f"{base_date} {shift_doc.start_time}")
    shift_end_dt = get_datetime(f"{base_date} {shift_doc.end_time}")
    if shift_end_dt <= shift_start_dt:
        shift_end_dt = add_to_date(shift_end_dt, days=1)
    return add_to_date(shift_end_dt, minutes=shift_doc.allow_check_out_after_shift_end_time or 0)


def execute():
    if frappe.db.get_single_value("HR Settings", "custom_disable_checkout_window_guard"):
        return

    stale_ins = frappe.db.sql("""
        SELECT ec.name, ec.employee, ec.time, ec.shift, ec.shift_start, ec.shift_actual_end
        FROM `tabEmployee Checkin` ec
        WHERE ec.log_type = 'IN'
          AND IFNULL(ec.custom_auto_closed, 0) = 0
          AND ec.shift IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM `tabEmployee Checkin` ec2
              WHERE ec2.employee = ec.employee
                AND ec2.log_type = 'OUT'
                AND ec2.time > ec.time
                AND ec2.time <= DATE_ADD(ec.time, INTERVAL 24 HOUR)
                AND NOT EXISTS (
                    SELECT 1 FROM `tabEmployee Checkin` ec3
                    WHERE ec3.employee = ec.employee
                      AND ec3.log_type = 'IN'
                      AND ec3.time > ec.time
                      AND ec3.time < ec2.time
                )
          )
    """, as_dict=True)

    for log in stale_ins:
        try:
            _close_if_window_passed(log)
        except Exception:
            frappe.log_error(
                title=f"Auto-close stale checkin failed: {log.name}",
                message=frappe.get_traceback(),
            )


def _close_if_window_passed(log, commit=True):
    log = frappe._dict(log)
    shift = frappe.db.get_value(
        "Shift Type",
        log.shift,
        ["start_time", "end_time", "allow_check_out_after_shift_end_time"],
        as_dict=True,
    )
    if not shift:
        return None

    cutoff = compute_shift_checkout_cutoff(
        log.time,
        shift,
        shift_start=log.get("shift_start"),
        shift_actual_end=log.get("shift_actual_end"),
    )

    if now_datetime() <= cutoff:
        return None

    if frappe.db.get_value("Employee", log.employee, "status") != "Active":
        return None

    # Serialize concurrent cron & PWA sync auto-close attempts per employee
    frappe.db.sql("SELECT name FROM `tabEmployee` WHERE name = %s FOR UPDATE", (log.employee,))

    # Guard: do not auto-close if the employee legitimately checked out within their shift cutoff
    has_out = frappe.db.exists(
        "Employee Checkin",
        {
            "employee": log.employee,
            "log_type": "OUT",
            "time": ["between", [log.time, cutoff]],
        },
    )
    if has_out:
        return None

    if frappe.db.exists("Employee Checkin", {
        "employee": log.employee,
        "time": cutoff,
        "custom_auto_closed": 1,
    }):
        return None

    att_date = getdate(log.get("shift_start") or log.time)
    out_doc = frappe.new_doc("Employee Checkin")
    out_doc.employee = log.employee
    out_doc.log_type = "OUT"
    out_doc.time = cutoff
    out_doc.shift = log.shift
    if log.get("shift_start"):
        out_doc.shift_start = log.get("shift_start")
    out_doc.custom_auto_closed = 1
    out_doc.skip_auto_attendance = 0
    # Link to existing Attendance after insert (stock validate_time_change rejects
    # inserting a new Employee Checkin with `attendance` pre-populated).
    existing_att = frappe.db.get_value(
        "Attendance",
        {
            "employee": log.employee,
            "attendance_date": att_date,
            "docstatus": 1,
        },
        "name",
    )
    out_doc.flags.ignore_permissions = True
    out_doc.insert()

    if existing_att:
        frappe.db.set_value(
            "Employee Checkin",
            out_doc.name,
            "attendance",
            existing_att,
            update_modified=False,
        )
        out_doc.attendance = existing_att

        from hrms_custom.hrms_custom.utils.force_absent_missing_checkout import (
            reconcile_missing_checkout_for_employee_date,
        )

        reconcile_missing_checkout_for_employee_date(
            log.employee,
            att_date,
            attendance_name=existing_att,
            commit=False,
        )

    if commit:
        frappe.db.commit()
    return out_doc
