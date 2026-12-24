import frappe
from frappe.utils import cint, getdate


def execute(dry_run=False):
    """Clear stale custom_late_lop_applied / custom_late_grace_used flags on
    submitted Attendance rows that already have a linked Leave Application.

    Idempotent: safe to re-run. When custom_late_grace_used was cleared,
    re-evaluates that employee's payroll cycle so freed grace days cascade.
    """
    att_meta = frappe.get_meta("Attendance")
    has_late_lop = att_meta.has_field("custom_late_lop_applied")
    has_late_grace = att_meta.has_field("custom_late_grace_used")
    if not (has_late_lop or has_late_grace):
        return {"updated": 0, "rows": []}

    conds = []
    if has_late_lop:
        conds.append("COALESCE(custom_late_lop_applied, 0) = 1")
    if has_late_grace:
        conds.append("COALESCE(custom_late_grace_used, 0) = 1")
    flag_cond = " OR ".join(conds)

    select_cols = ["name", "employee", "attendance_date", "status", "leave_type", "leave_application"]
    if has_late_lop:
        select_cols.append("custom_late_lop_applied")
    if has_late_grace:
        select_cols.append("custom_late_grace_used")

    rows = frappe.db.sql(
        f"""
        SELECT {", ".join(select_cols)}
        FROM `tabAttendance`
        WHERE docstatus = 1
          AND status IN ('Half Day', 'On Leave')
          AND COALESCE(leave_application, '') != ''
          AND ({flag_cond})
        ORDER BY attendance_date ASC, name ASC
        """,
        as_dict=True,
    )

    if dry_run or not rows:
        return {"updated": 0, "dry_run": bool(dry_run), "rows": rows}

    from hrms_custom.hrms_custom.utils.late_lop_engine import evaluate_cycle, get_current_cycle_dates

    grace_cycles_to_reeval = set()
    update_vals = {}
    if has_late_lop:
        update_vals["custom_late_lop_applied"] = 0
    if has_late_grace:
        update_vals["custom_late_grace_used"] = 0

    for row in rows:
        if has_late_grace and cint(row.get("custom_late_grace_used")):
            cs, ce = get_current_cycle_dates(getdate(row.attendance_date))
            grace_cycles_to_reeval.add((row.employee, cs, ce))
        frappe.db.set_value("Attendance", row.name, update_vals, update_modified=True)

    for emp, cs, ce in sorted(grace_cycles_to_reeval):
        evaluate_cycle(emp, cs, ce, apply=True)

    return {"updated": len(rows), "dry_run": False, "rows": rows}
