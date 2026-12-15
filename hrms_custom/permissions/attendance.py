import frappe


def _get_employee_for_user(user):
	active = frappe.get_all(
		"Employee",
		filters={"user_id": user, "status": "Active"},
		pluck="name",
		order_by="date_of_joining desc, creation desc",
		limit=1,
	)
	if active:
		return active[0]
	latest = frappe.get_all(
		"Employee",
		filters={"user_id": user},
		pluck="name",
		order_by="date_of_joining desc, creation desc",
		limit=1,
	)
	return latest[0] if latest else None


def get_permission_query_conditions(user):
	if not user:
		user = frappe.session.user

	allowed_roles = ["HR Manager", "HR User", "System Manager", "Administrator"]
	user_roles = frappe.get_roles(user)

	if user == "Administrator" or any(role in user_roles for role in allowed_roles):
		return ""

	employee = _get_employee_for_user(user)
	if not employee:
		return "1=0"

	employee_escaped = frappe.db.escape(employee)
	return f"`tabAttendance`.`employee` = {employee_escaped}"


def has_permission(doc, ptype="read", user=None):
	if not user:
		user = frappe.session.user

	if user == "Administrator" or any(
		role in frappe.get_roles(user) for role in ("HR Manager", "HR User", "System Manager")
	):
		return True

	if isinstance(doc, str):
		return True

	employee = _get_employee_for_user(user)
	return bool(employee and getattr(doc, "employee", None) == employee)
