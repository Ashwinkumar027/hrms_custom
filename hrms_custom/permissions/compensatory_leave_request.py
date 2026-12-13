import frappe


HR_UNRESTRICTED_ROLES = {"HR Manager", "HR User", "System Manager"}


def _is_hr_or_admin(user):
    if user == "Administrator":
        return True
    return bool(set(frappe.get_roles(user)) & HR_UNRESTRICTED_ROLES)


def get_permission_query_conditions(user=None):
    if not user:
        user = frappe.session.user

    if _is_hr_or_admin(user):
        return None

    user_escaped = frappe.db.escape(user)
    return f"""
        (
            `tabCompensatory Leave Request`.owner = {user_escaped}
            OR EXISTS (
                SELECT 1
                FROM `tabEmployee` e
                LEFT JOIN `tabEmployee` mgr ON mgr.name = e.reports_to
                WHERE e.name = `tabCompensatory Leave Request`.employee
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

    if _is_hr_or_admin(user):
        return True

    if isinstance(doc, str):
        return ptype in ("read", "create")

    if getattr(doc, "owner", None) == user:
        return True

    emp_name = getattr(doc, "employee", None)
    if not emp_name:
        return False

    emp = frappe.db.get_value(
        "Employee",
        emp_name,
        ["user_id", "leave_approver", "reports_to"],
        as_dict=True,
    )
    if not emp:
        return False

    if emp.user_id == user:
        return True

    if emp.leave_approver == user:
        return True

    if emp.reports_to:
        mgr_user = frappe.db.get_value("Employee", emp.reports_to, "user_id")
        if mgr_user == user:
            return True

    return False
