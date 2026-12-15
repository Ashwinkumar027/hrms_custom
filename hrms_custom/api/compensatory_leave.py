import frappe
from frappe import _
from frappe.utils import cint, format_date
from hrms_custom.overrides.compensatory_leave_request import _send_compoff_notification


def _get_employee_for_user(user: str | None = None) -> str | None:
    if not user:
        user = frappe.session.user
    return frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")


def is_authorized_approver(employee: str, user: str | None = None) -> bool:
    if not user:
        user = frappe.session.user

    if user == "Administrator":
        return True

    user_roles = frappe.get_roles(user)
    current_employee = _get_employee_for_user(user)

    # Self-approval strictly forbidden
    if current_employee and current_employee == employee:
        return False

    if "HR Manager" in user_roles or "HR User" in user_roles:
        return True

    emp_doc = frappe.db.get_value(
        "Employee", employee, ["leave_approver", "reports_to"], as_dict=True
    )
    if not emp_doc:
        return False

    if emp_doc.leave_approver == user:
        return True
    if current_employee and emp_doc.reports_to == current_employee:
        return True

    return False


def get_authorized_employees(user: str | None = None) -> list[str]:
    """
    Returns a list of employee IDs the user is authorized to approve for.
    Always excludes the user's own employee record.
    """
    if not user:
        user = frappe.session.user

    user_roles = frappe.get_roles(user)
    current_employee = _get_employee_for_user(user)

    if user == "Administrator" or "HR Manager" in user_roles or "HR User" in user_roles:
        employees = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name")
        if current_employee and current_employee in employees:
            employees.remove(current_employee)
        return employees

    Employee = frappe.qb.DocType("Employee")
    query = (
        frappe.qb.from_(Employee)
        .select(Employee.name)
        .where(Employee.status == "Active")
    )

    conditions = Employee.leave_approver == user
    if current_employee:
        query = query.where(Employee.name != current_employee)
        conditions = conditions | (Employee.reports_to == current_employee)

    query = query.where(conditions)
    rows = query.run(as_dict=True)
    return [r.name for r in rows]


@frappe.whitelist()
def get_compensatory_leave_types() -> list[str]:
    """
    Returns active leave type names configured as compensatory (is_compensatory=1).
    """
    return frappe.get_all(
        "Leave Type",
        filters={"is_compensatory": 1},
        pluck="name",
        order_by="name asc",
    )


@frappe.whitelist()
def get_team_compensatory_leave_requests(limit: int | None = 50) -> list[dict]:
    return get_compensatory_leave_requests(for_approval=1, limit=limit)


@frappe.whitelist()
def get_compensatory_leave_requests(
    for_approval: int | str | bool = False,
    limit: int | None = 50,
) -> list[dict]:
    for_approval = cint(for_approval)
    current_employee = _get_employee_for_user()
    limit = min(cint(limit) or 50, 200)

    fields = [
        "name",
        "employee",
        "employee_name",
        "department",
        "leave_type",
        "work_from_date",
        "work_end_date",
        "half_day",
        "half_day_date",
        "reason",
        "docstatus",
        "custom_status",
        "custom_rejection_reason",
        "modified",
        "creation",
    ]

    if for_approval:
        authorized_employees = get_authorized_employees()
        if not authorized_employees:
            return []

        # Bypass caller's self-only Employee User Permission strictly after explicit
        # get_authorized_employees() filtering, and include NULL/empty custom_status drafts.
        placeholders = ", ".join(["%s"] * len(authorized_employees))
        col_list = ", ".join(f"`{f}`" for f in fields)
        return frappe.db.sql(
            f"""
            SELECT {col_list}
            FROM `tabCompensatory Leave Request`
            WHERE docstatus = 0
              AND employee IN ({placeholders})
              AND COALESCE(custom_status, '') NOT IN ('Rejected', 'Cancelled', 'Approved')
            ORDER BY creation DESC
            LIMIT %s
            """,
            (*authorized_employees, limit),
            as_dict=True,
        )
    else:
        if not current_employee:
            return []

        return frappe.get_all(
            "Compensatory Leave Request",
            fields=fields,
            filters=[
                ["employee", "=", current_employee],
            ],
            order_by="creation desc",
            limit=limit,
        )


@frappe.whitelist()
def approve_compensatory_leave_request(docname: str, expected_modified: str | None = None) -> dict:
    if not docname:
        frappe.throw(_("Document name is mandatory"))

    frappe.db.sql("SELECT name FROM `tabCompensatory Leave Request` WHERE name = %s FOR UPDATE", docname)
    doc = frappe.get_doc("Compensatory Leave Request", docname)

    if not is_authorized_approver(doc.employee):
        frappe.throw(_("You are not permitted to approve this request."), frappe.PermissionError)

    if doc.docstatus != 0 or doc.custom_status in ("Rejected", "Cancelled", "Approved"):
        frappe.throw(_("This Compensatory Leave Request has already been processed."))

    if expected_modified and str(doc.modified) != str(expected_modified):
        frappe.throw(
            _("This request was modified while you were reviewing it. Please refresh and try again."),
            frappe.ValidationError,
        )

    doc.flags.ignore_permissions = True
    doc.submit()

    return {
        "status": "Approved",
        "docname": doc.name,
        "employee": doc.employee,
    }


@frappe.whitelist()
def reject_compensatory_leave_request(docname: str, reason: str | None = None, expected_modified: str | None = None) -> dict:
    if not docname:
        frappe.throw(_("Document name is mandatory"))

    frappe.db.sql("SELECT name FROM `tabCompensatory Leave Request` WHERE name = %s FOR UPDATE", docname)
    doc = frappe.get_doc("Compensatory Leave Request", docname)

    if not is_authorized_approver(doc.employee):
        frappe.throw(_("You are not permitted to reject this request."), frappe.PermissionError)

    if doc.docstatus != 0 or doc.custom_status in ("Rejected", "Cancelled", "Approved"):
        frappe.throw(_("This Compensatory Leave Request has already been processed."))

    if expected_modified and str(doc.modified) != str(expected_modified):
        frappe.throw(
            _("This request was modified while you were reviewing it. Please refresh and try again."),
            frappe.ValidationError,
        )

    clean_reason = (reason or "").strip()
    doc.custom_status = "Rejected"
    doc.custom_rejection_reason = clean_reason
    doc.flags.allow_status_update = True
    doc.flags.ignore_permissions = True
    doc.save()

    emp_user = frappe.db.get_value("Employee", doc.employee, "user_id")
    if emp_user:
        reason_suffix = _(" Reason: {0}").format(clean_reason) if clean_reason else ""
        _send_compoff_notification(
            to_user=emp_user,
            subject=_("Comp-Off Credit Request Rejected"),
            message=_("Your Comp-Off Credit Request for {0} to {1} was rejected.{2}").format(
                format_date(doc.work_from_date), format_date(doc.work_end_date), reason_suffix
            ),
            ref_name=doc.name,
        )

    return {
        "status": "Rejected",
        "docname": doc.name,
        "reason": clean_reason,
    }


@frappe.whitelist()
def cancel_compensatory_leave_request(docname: str) -> dict:
    if not docname:
        frappe.throw(_("Document name is mandatory"))

    frappe.db.sql("SELECT name FROM `tabCompensatory Leave Request` WHERE name = %s FOR UPDATE", docname)
    doc = frappe.get_doc("Compensatory Leave Request", docname)

    emp_user = frappe.db.get_value("Employee", doc.employee, "user_id")
    roles = frappe.get_roles(frappe.session.user)
    is_owner = frappe.session.user in (doc.owner, emp_user)
    is_hr = frappe.session.user == "Administrator" or "HR Manager" in roles or "HR User" in roles
    if not (is_owner or is_hr):
        frappe.throw(_("You are not permitted to withdraw this request."), frappe.PermissionError)

    if doc.docstatus != 0 or doc.custom_status in ("Rejected", "Cancelled", "Approved"):
        frappe.throw(_("Only pending requests can be withdrawn."))

    doc.custom_status = "Cancelled"
    doc.flags.allow_status_update = True
    doc.flags.ignore_permissions = True
    doc.save()

    return {
        "status": "Cancelled",
        "docname": doc.name,
    }
