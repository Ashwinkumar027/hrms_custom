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
    downline_clause = ""
    mgr_emps = frappe.get_all("Employee", filters={"user_id": user}, pluck="name")
    if mgr_emps:
        from hrms_custom.hrms_custom.report.consolidated_attendance_sheet.consolidated_attendance_sheet import (
            _get_downward_chain,
        )

        downline = set()
        for me in mgr_emps:
            downline.update(_get_downward_chain(me))
        if downline:
            escaped_ids = ", ".join(frappe.db.escape(eid) for eid in sorted(downline))
            downline_clause = f"OR e.name IN ({escaped_ids})"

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
                    {downline_clause}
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
        doc_row = frappe.db.get_value(
            "Attendance Request", doc, ["owner", "employee"], as_dict=True
        )
        if not doc_row:
            return False
        doc = doc_row

    if getattr(doc, "owner", None) == user:
        return True

    emp_name = getattr(doc, "employee", None)
    if not emp_name:
        return False

    from hrms_custom.api.attendance_report import is_authorized_attendance_viewer

    return is_authorized_attendance_viewer(emp_name, user=user)
