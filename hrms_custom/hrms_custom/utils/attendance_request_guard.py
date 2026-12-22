import frappe

FULL_DAY_REASONS = ["Regularization", "On Duty", "Work From Home"]


def get_default_lwp_leave_type():
    """Return the active LWP Leave Type name, preferring 'Loss of Pay' when flagged is_lwp=1."""
    if frappe.db.exists("Leave Type", {"name": "Loss of Pay", "is_lwp": 1}):
        return "Loss of Pay"
    lwp = frappe.db.get_value("Leave Type", {"is_lwp": 1}, "name", order_by="creation asc")
    return lwp or "Loss of Pay"


def has_full_day_request(attendance_name):
    """True if this Attendance is tied to an approved full-day Attendance Request."""
    meta = frappe.get_meta("Attendance")
    fields = [f for f in ("custom_attendance_request", "attendance_request") if meta.has_field(f)]
    if not fields:
        return False
    row = frappe.db.get_value("Attendance", attendance_name, fields, as_dict=True)
    if not row:
        return False
    for f in fields:
        req = row.get(f)
        if req:
            data = frappe.db.get_value(
                "Attendance Request", req, ["docstatus", "reason", "half_day"], as_dict=True
            )
            if data and data.docstatus == 1 and not data.half_day and data.reason in FULL_DAY_REASONS:
                return True
    return False


def has_full_day_request_for_date(employee, attendance_date):
    """True if employee has an approved full-day Attendance Request covering attendance_date."""
    if not employee or not attendance_date:
        return False
    return bool(
        frappe.db.exists(
            "Attendance Request",
            {
                "employee": employee,
                "docstatus": 1,
                "half_day": 0,
                "reason": ["in", FULL_DAY_REASONS],
                "from_date": ["<=", attendance_date],
                "to_date": [">=", attendance_date],
            },
        )
    )
