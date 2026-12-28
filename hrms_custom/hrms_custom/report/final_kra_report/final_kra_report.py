import frappe
from frappe import _
from frappe.utils import flt

from hrms_custom.hrms_custom.utils.pms_utils import (
	clamp_pms_score,
	get_employee_for_user,
	is_hr_admin,
	is_stage_expired,
	resolve_grade_for_score,
)


def execute(filters: dict | None = None):
	filters = frappe._dict(filters or {})
	columns = get_columns()
	data = get_data(filters)
	return columns, data


def get_columns() -> list[dict]:
	return [
		{"fieldname": "appraisal", "label": _("Appraisal"), "fieldtype": "Link", "options": "Appraisal", "width": 140},
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": _("Employee Name"), "fieldtype": "Data", "width": 150},
		{"fieldname": "department", "label": _("Department"), "fieldtype": "Link", "options": "Department", "width": 130},
		{"fieldname": "designation", "label": _("Designation"), "fieldtype": "Link", "options": "Designation", "width": 130},
		{"fieldname": "custom_pms_stage", "label": _("Stage"), "fieldtype": "Data", "width": 130},
		{"fieldname": "custom_employee_kra_score", "label": _("Employee KRA KPI"), "fieldtype": "Float", "precision": 2, "width": 135},
		{"fieldname": "custom_manager_kra_score", "label": _("Appraiser KRA KPI"), "fieldtype": "Float", "precision": 2, "width": 155},
		{"fieldname": "custom_reviewer_kra_score", "label": _("Reviewer KRA KPI"), "fieldtype": "Float", "precision": 2, "width": 160},
		{"fieldname": "custom_final_kra_score", "label": _("Final KRA KPI"), "fieldtype": "Float", "precision": 2, "width": 120},
		{"fieldname": "custom_final_grade", "label": _("Final Grade"), "fieldtype": "Data", "width": 95},
		{"fieldname": "custom_ready_for_promotion", "label": _("Recommend Promotion (Appraiser)"), "fieldtype": "Data", "width": 185},
		{"fieldname": "custom_reviewer_promotion_approval", "label": _("Promotion (Reviewer)"), "fieldtype": "Data", "width": 140},
		{"fieldname": "custom_requested_promotion_role", "label": _("Requested Role"), "fieldtype": "Link", "options": "Designation", "width": 140},
		{"fieldname": "custom_leadership_approver", "label": _("Leadership Editor"), "fieldtype": "Link", "options": "Employee", "width": 140},
		{"fieldname": "custom_final_edited_by", "label": _("Calibrated By"), "fieldtype": "Link", "options": "User", "width": 140},
		{"fieldname": "custom_final_edit_remark", "label": _("Calibration Remark"), "fieldtype": "Data", "width": 180},
	]


def get_data(filters: frappe._dict) -> list[dict]:
	user = frappe.session.user
	roles = frappe.get_roles(user)
	hr_or_admin = is_hr_admin(user) or "HR User" in roles

	conditions = ["a.docstatus != 2", "COALESCE(a.custom_pms_enabled, 0) = 1"]
	params = {}

	for key in ("company", "appraisal_cycle", "department", "designation", "employee"):
		if filters.get(key):
			conditions.append(f"a.{key} = %({key})s")
			params[key] = filters.get(key)

	# Option A: Non-HR users see ONLY Final Calibration & Completed appraisals in their subtree/assignments.
	# HR Admin / HR User sees all stages for tracking (strictly View-Only).
	if not hr_or_admin:
		user_emp = get_employee_for_user(user)
		if not user_emp:
			return []
		conditions.append("a.custom_pms_stage IN ('Final Calibration', 'Completed')")
		params["user_emp"] = user_emp
		lft, rgt = frappe.db.get_value("Employee", user_emp, ["lft", "rgt"]) or (0, 0)
		if lft and rgt:
			params["mgr_lft"] = int(lft)
			params["mgr_rgt"] = int(rgt)
			conditions.append(
				"(a.custom_first_reporting = %(user_emp)s OR a.custom_second_reporting = %(user_emp)s OR a.custom_leadership_approver = %(user_emp)s OR (e.lft > %(mgr_lft)s AND e.rgt < %(mgr_rgt)s))"
			)
		else:
			conditions.append(
				"(a.custom_first_reporting = %(user_emp)s OR a.custom_second_reporting = %(user_emp)s OR a.custom_leadership_approver = %(user_emp)s)"
			)

	where_sql = " AND ".join(conditions)
	rows = frappe.db.sql(
		f"""
		SELECT
			a.name AS appraisal,
			a.employee,
			a.employee_name,
			a.department,
			a.designation,
			a.custom_pms_stage,
			a.custom_employee_kra_score,
			a.custom_manager_kra_score,
			a.custom_reviewer_kra_score,
			a.custom_final_kra_score,
			a.custom_final_grade,
			a.custom_ready_for_promotion,
			a.custom_reviewer_promotion_approval,
			a.custom_requested_promotion_role,
			a.custom_leadership_approver,
			a.custom_final_edited_by,
			a.custom_final_edit_remark
		FROM `tabAppraisal` a
		INNER JOIN `tabEmployee` e ON e.name = a.employee
		WHERE {where_sql}
		ORDER BY a.appraisal_cycle DESC, a.custom_final_kra_score DESC
		LIMIT 10000
		""",
		params,
		as_dict=True,
	)

	return rows


@frappe.whitelist()
def can_edit_any_final_rating() -> dict:
	"""Return {can_edit, employee} if the logged-in user is assigned as Leadership on at least one Final Calibration Appraisal."""
	emp = get_employee_for_user()
	if not emp:
		return {"can_edit": False, "employee": None}
	has_any = bool(
		frappe.db.exists(
			"Appraisal",
			{
				"custom_leadership_approver": emp,
				"custom_pms_stage": "Final Calibration",
				"docstatus": ["!=", 2],
			},
		)
	)
	return {"can_edit": has_any, "employee": emp}


@frappe.whitelist()
def edit_final_rating(appraisal: str, new_score: float, remark: str) -> dict:
	"""Allow only the Appraisal's assigned Leadership (Final Report Editor) to calibrate Final KRA Score.

	HR Admin / HR User has strictly view-only access on Screen 7 (Final KRA Report).
	"""
	user = frappe.session.user
	approver_emp = get_employee_for_user(user)
	doc = frappe.get_doc("Appraisal", appraisal)

	if doc.docstatus == 2:
		frappe.throw(_("Cannot edit a cancelled Appraisal."))

	if doc.get("custom_pms_stage") != "Final Calibration":
		frappe.throw(
			_("Final Rating can only be edited when Appraisal is in 'Final Calibration' stage (currently '{0}').").format(
				doc.get("custom_pms_stage")
			),
			frappe.PermissionError,
		)

	if not approver_emp or doc.get("custom_leadership_approver") != approver_emp:
		frappe.throw(
			_("Only the assigned Leadership (Final Report Editor) for this employee can edit Final Ratings. HR Admin has view-only access on Screen 7."),
			frappe.PermissionError,
		)

	if is_stage_expired(doc, "Final Calibration"):
		frappe.throw(
			_("The Final Report Editing deadline has expired. Please contact HR Admin."),
			frappe.PermissionError,
		)

	score_val = flt(new_score, 2)
	if score_val < 0.0 or score_val > 5.0:
		frappe.throw(_("Final KRA Score must be between 0.00 and 5.00."))
	score_val = clamp_pms_score(score_val)

	remark = (remark or "").strip()
	if not remark:
		frappe.throw(_("A remark is mandatory when editing the Final KRA Score."))

	old_score = flt(doc.get("custom_final_kra_score"), 2)
	new_grade = resolve_grade_for_score(doc.appraisal_cycle, score_val)

	doc.db_set("custom_final_kra_score", score_val, update_modified=True)
	doc.db_set("final_score", score_val, update_modified=False)
	doc.db_set("custom_final_grade", new_grade, update_modified=False)
	doc.db_set("custom_final_edited_by", user, update_modified=False)
	doc.db_set("custom_final_edit_remark", remark, update_modified=False)

	doc.add_comment(
		"Comment",
		_("Final KRA Score calibrated from <b>{0}</b> to <b>{1}</b> (Grade: <b>{2}</b>) by {3}.<br><b>Remark:</b> {4}").format(
			old_score, score_val, new_grade, user, frappe.utils.escape_html(remark)
		),
	)

	return {
		"appraisal": doc.name,
		"custom_final_kra_score": score_val,
		"custom_final_grade": new_grade,
		"custom_final_edited_by": user,
	}
