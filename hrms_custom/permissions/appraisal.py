import frappe
from frappe.utils import cint

from hrms_custom.hrms_custom.utils.pms_utils import (
	get_employee_for_user,
	is_employee_in_subtree,
	is_hr_admin,
	is_stage_expired,
)


def get_permission_query_conditions(user: str | None = None):
	user = user or frappe.session.user
	roles = frappe.get_roles(user)

	if is_hr_admin(user) or "HR User" in roles:
		return None

	emp = get_employee_for_user(user)
	if not emp:
		return "1=0"

	emp_escaped = frappe.db.escape(emp)
	conditions = [
		f"`tabAppraisal`.employee = {emp_escaped}",
		f"`tabAppraisal`.custom_first_reporting = {emp_escaped}",
		f"`tabAppraisal`.custom_second_reporting = {emp_escaped}",
		f"`tabAppraisal`.custom_leadership_approver = {emp_escaped}",
	]

	if "PMS Final Approver" in roles:
		lft, rgt = frappe.db.get_value("Employee", emp, ["lft", "rgt"]) or (0, 0)
		if lft and rgt:
			conditions.append(
				f"""EXISTS (
					SELECT 1 FROM `tabEmployee` sub_emp
					WHERE sub_emp.name = `tabAppraisal`.employee
					AND sub_emp.lft > {int(lft)} AND sub_emp.rgt < {int(rgt)}
				)"""
			)

	return f"({' OR '.join(conditions)})"


def has_permission(doc, ptype: str = "read", user: str | None = None):
	user = user or frappe.session.user
	roles = frappe.get_roles(user)

	if is_hr_admin(user):
		return True

	if "HR User" in roles and ptype == "read":
		return True

	if isinstance(doc, str):
		return True

	emp = get_employee_for_user(user)
	if not emp:
		return False

	is_self = doc.employee == emp
	is_first = getattr(doc, "custom_first_reporting", None) == emp
	is_second = getattr(doc, "custom_second_reporting", None) == emp
	is_leadership = getattr(doc, "custom_leadership_approver", None) == emp
	is_subtree_viewer = "PMS Final Approver" in roles and is_employee_in_subtree(emp, doc.employee)

	if ptype == "read":
		return is_self or is_first or is_second or is_leadership or is_subtree_viewer

	if ptype == "write":
		if not cint(getattr(doc, "custom_pms_enabled", 0)):
			return is_self or is_first

		if is_stage_expired(doc):
			return False

		stage = getattr(doc, "custom_pms_stage", None)
		if stage in ("Goal Setting", "Goal Rejected", "Self Rating"):
			return is_self
		if stage in ("Pending Goal Approval", "Pending Review 1"):
			return is_first
		if stage == "Pending Review 2":
			return is_second
		if stage == "Final Calibration":
			return is_leadership
		return False

	return False
