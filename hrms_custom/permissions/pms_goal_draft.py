import frappe

from hrms_custom.hrms_custom.utils.pms_utils import get_employee_for_user, is_hr_admin


def get_permission_query_conditions(user: str | None = None):
	user = user or frappe.session.user
	if is_hr_admin(user):
		return None

	emp = get_employee_for_user(user)
	if not emp:
		return "1=0"

	return f"`tabPMS Goal Draft`.employee = {frappe.db.escape(emp)}"


def has_permission(doc, ptype: str = "read", user: str | None = None):
	user = user or frappe.session.user
	if is_hr_admin(user):
		return True

	if isinstance(doc, str):
		return True

	emp = get_employee_for_user(user)
	if not emp:
		return False

	return doc.employee == emp and ptype in ("read", "write", "create")
