import frappe


def get_permission_query_conditions(user):
    if not user:
        user = frappe.session.user

    roles = frappe.get_roles(user)

    # These roles get full unrestricted access via DocPerm — no extra filter needed
    if (
        user == "Administrator"
        or "System Manager" in roles
        or "HR Manager" in roles
        or "HR User" in roles
    ):
        return None

    user_escaped = frappe.db.escape(user)

    return f"""
        (
            `tabAttendance Request`.owner = {user_escaped}
            OR EXISTS (
                SELECT 1
                FROM `tabEmployee` e
                LEFT JOIN `tabEmployee` mgr ON mgr.name = e.reports_to
                WHERE e.name = `tabAttendance Request`.employee
                AND (
                    e.user_id = {user_escaped}
                    OR e.leave_approver = {user_escaped}
                    OR mgr.user_id = {user_escaped}
                )
            )
        )
    """


def has_permission(doc, ptype="read", user=None):
    if not user:
        user = frappe.session.user

    roles = frappe.get_roles(user)
    if (
        user == "Administrator"
        or "System Manager" in roles
        or "HR Manager" in roles
        or "HR User" in roles
    ):
        return True

    if isinstance(doc, str):
        return True

    if getattr(doc, "owner", None) == user:
        return True

    emp_name = getattr(doc, "employee", None)
    if not emp_name:
        return False

    emp = frappe.db.get_value("Employee", emp_name, ["user_id", "leave_approver", "reports_to"], as_dict=True)
    if not emp:
        return False

    if emp.user_id == user or emp.leave_approver == user:
        return True

    if emp.reports_to:
        mgr_user = frappe.db.get_value("Employee", emp.reports_to, "user_id")
        if mgr_user == user:
            return True

    return False
