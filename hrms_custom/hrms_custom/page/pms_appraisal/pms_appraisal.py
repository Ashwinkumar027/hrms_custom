import json

import frappe
from frappe import _
from frappe.utils import cint, flt

from hrms_custom.hrms_custom.utils.pms_utils import (
	get_effective_stage_deadline,
	get_employee_for_user,
	is_employee_in_subtree,
	is_hr_admin,
	is_stage_expired,
)

PERSPECTIVES = ["Financial", "Customer", "Process", "Team and Growth"]

VALID_ACTIONS = {
	"submit_goals",
	"approve_goals",
	"reject_goals",
	"submit_self_rating",
	"submit_review_1",
	"submit_review_2",
	"send_back_to_manager",
}


def _get_employee_display(emp_id: str | None) -> str:
	if not emp_id:
		return "-"
	name = frappe.db.get_value("Employee", emp_id, "employee_name")
	return f"{emp_id} — {name}" if name else emp_id


def _is_assigned_stage_actor(doc, current_emp: str | None) -> bool:
	if not current_emp:
		return False
	stage = doc.custom_pms_stage
	if stage in ("Goal Setting", "Goal Rejected", "Self Rating"):
		return current_emp == doc.employee
	if stage in ("Pending Goal Approval", "Pending Review 1"):
		return current_emp == doc.custom_first_reporting
	if stage == "Pending Review 2":
		return current_emp == doc.custom_second_reporting
	return False


@frappe.whitelist()
def get_my_pms_tasks(appraisal_cycle: str | None = None) -> dict:
	"""Return role-aware PMS Appraisal inbox grouped into Self, Action Needed, Team Appraisals, and All (HR)."""
	hr_admin = is_hr_admin()
	current_emp = get_employee_for_user()

	filters = {"custom_pms_enabled": 1, "docstatus": ["!=", 2]}
	if appraisal_cycle:
		filters["appraisal_cycle"] = appraisal_cycle

	records = frappe.get_list(
		"Appraisal",
		filters=filters,
		fields=[
			"name",
			"employee",
			"employee_name",
			"company",
			"appraisal_cycle",
			"start_date",
			"end_date",
			"custom_pms_stage",
			"custom_first_reporting",
			"custom_second_reporting",
			"custom_leadership_approver",
			"custom_final_kra_score",
			"custom_final_grade",
			"custom_ext_goal_setting_deadline",
			"custom_ext_goal_approval_deadline",
			"custom_ext_self_rating_deadline",
			"custom_ext_review_1_deadline",
			"custom_ext_review_2_deadline",
			"custom_ext_final_report_edit_deadline",
		],
		order_by="modified desc",
		limit=500,
	)

	cycles = frappe.get_all(
		"Appraisal Cycle",
		filters={"custom_pms_enabled": 1},
		pluck="name",
		order_by="creation desc",
		limit=100,
	)

	action_needed = []
	my_own = []
	team_appraisals = []
	all_appraisals = []

	for row in records:
		doc_proxy = frappe._dict(row)
		deadline = get_effective_stage_deadline(doc_proxy)
		expired = is_stage_expired(doc_proxy)
		stage = row.custom_pms_stage or "Goal Setting"
		stage_label = (
			"Appraiser Review"
			if stage == "Pending Review 1"
			else "Reviewer Review"
			if stage == "Pending Review 2"
			else stage
		)

		item = {
			"name": row.name,
			"employee": row.employee,
			"employee_name": row.employee_name or row.employee,
			"company": row.company,
			"appraisal_cycle": row.appraisal_cycle,
			"stage": stage,
			"stage_label": stage_label,
			"deadline": str(deadline) if deadline else "",
			"is_expired": expired,
			"final_score": flt(row.custom_final_kra_score, 2) if row.custom_final_kra_score else None,
			"final_grade": row.custom_final_grade or "",
			"needs_my_action": False,
		}

		is_mine = bool(current_emp and row.employee == current_emp)
		needs_action = False
		if current_emp and stage != "Completed" and not expired:
			if stage in ("Goal Setting", "Goal Rejected", "Self Rating") and row.employee == current_emp:
				needs_action = True
			elif stage in ("Pending Goal Approval", "Pending Review 1") and row.custom_first_reporting == current_emp:
				needs_action = True
			elif stage == "Pending Review 2" and row.custom_second_reporting == current_emp:
				needs_action = True
			elif stage == "Final Calibration" and row.custom_leadership_approver == current_emp:
				needs_action = True

		is_team_member = False
		if current_emp and not is_mine:
			if current_emp in (
				row.custom_first_reporting,
				row.custom_second_reporting,
				row.custom_leadership_approver,
			):
				is_team_member = True
			elif is_employee_in_subtree(current_emp, row.employee):
				is_team_member = True

		item["needs_my_action"] = needs_action
		if is_mine:
			my_own.append(item)
		elif needs_action:
			action_needed.append(item)
		elif is_team_member:
			team_appraisals.append(item)
		elif hr_admin:
			all_appraisals.append(item)

	return {
		"is_hr_admin": hr_admin,
		"current_employee": current_emp,
		"cycles": cycles,
		"selected_cycle": appraisal_cycle or "",
		"my_own": my_own,
		"action_needed": action_needed,
		"team_appraisals": team_appraisals,
		"all_appraisals": all_appraisals,
		"team_or_all": team_appraisals if not hr_admin else all_appraisals,
	}


@frappe.whitelist()
def get_pms_screen_data(appraisal_name: str) -> dict:
	"""Return structured data for rendering the dedicated stage-aware PMS Appraisal screen."""
	if not appraisal_name or not frappe.db.exists("Appraisal", appraisal_name):
		frappe.throw(_("Appraisal {0} not found.").format(appraisal_name), frappe.DoesNotExistError)

	frappe.has_permission("Appraisal", "read", appraisal_name, throw=True)
	doc = frappe.get_doc("Appraisal", appraisal_name)
	hr_admin = is_hr_admin()
	current_emp = get_employee_for_user()
	stage = doc.custom_pms_stage or "Goal Setting"
	expired = is_stage_expired(doc)
	deadline = get_effective_stage_deadline(doc)

	# HR Admin is strictly View-Only on the dedicated PMS Screen (consistent with Screen 7)
	assigned_actor = _is_assigned_stage_actor(doc, current_emp)
	can_act = assigned_actor and not expired and doc.docstatus != 2
	is_assigned_leadership = bool(current_emp and doc.custom_leadership_approver == current_emp)
	can_calibrate = is_assigned_leadership and stage == "Final Calibration" and not expired and doc.docstatus != 2

	kpis = []
	for row in doc.get("custom_pms_kpis") or []:
		kpis.append(
			{
				"name": row.name,
				"idx": row.idx,
				"perspective": row.perspective,
				"kra": row.kra or "",
				"kpi_description": row.kpi_description or "",
				"target_kpi": flt(row.target_kpi),
				"weightage": flt(row.weightage),
				"rating_slabs_info": "",
				"actual_achievement": row.actual_achievement,
				"self_rating": row.self_rating or "",
				"weighted_self_score": flt(row.weighted_self_score, 2),
				"employee_justification": row.employee_justification or "",
				"manager_rating": row.manager_rating or "",
				"weighted_manager_score": flt(row.weighted_manager_score, 2),
				"rating_gap": flt(row.rating_gap, 2),
				"manager_remarks": row.manager_remarks or "",
				"reviewer_rating": row.reviewer_rating or "",
				"weighted_reviewer_score": flt(row.weighted_reviewer_score, 2),
				"reviewer_remarks": row.reviewer_remarks or "",
			}
		)

	learning = []
	for row in doc.get("custom_learning_requests") or []:
		learning.append(
			{
				"name": row.name,
				"requested_by": row.requested_by or "Employee",
				"topic_or_course": row.topic_or_course or "",
				"where_to_learn": row.where_to_learn or "",
				"how_to_learn": row.how_to_learn or "",
			}
		)

	designations = frappe.get_all("Designation", pluck="name", order_by="name asc", limit=300)

	return {
		"name": doc.name,
		"company": doc.company,
		"employee": doc.employee,
		"employee_name": doc.employee_name or doc.employee,
		"department": doc.department or "",
		"designation": doc.designation or "",
		"appraisal_cycle": doc.appraisal_cycle,
		"start_date": str(doc.start_date) if doc.start_date else "",
		"end_date": str(doc.end_date) if doc.end_date else "",
		"custom_pms_enabled": cint(doc.custom_pms_enabled),
		"custom_pms_stage": stage,
		"custom_goals_locked": cint(doc.custom_goals_locked),
		"custom_goal_rejection_reason": doc.custom_goal_rejection_reason or "",
		"custom_first_reporting": doc.custom_first_reporting or "",
		"custom_first_reporting_display": _get_employee_display(doc.custom_first_reporting),
		"custom_second_reporting": doc.custom_second_reporting or "",
		"custom_second_reporting_display": _get_employee_display(doc.custom_second_reporting),
		"custom_leadership_approver": doc.custom_leadership_approver or "",
		"custom_leadership_approver_display": _get_employee_display(doc.custom_leadership_approver),
		"custom_employee_kra_score": flt(doc.custom_employee_kra_score, 2),
		"custom_manager_kra_score": flt(doc.custom_manager_kra_score, 2),
		"custom_reviewer_kra_score": flt(doc.custom_reviewer_kra_score, 2),
		"custom_final_kra_score": flt(doc.custom_final_kra_score, 2),
		"custom_final_grade": doc.custom_final_grade or "",
		"custom_final_edited_by": doc.custom_final_edited_by or "",
		"custom_final_edit_remark": doc.custom_final_edit_remark or "",
		"custom_additional_projects": doc.custom_additional_projects or "",
		"custom_ready_for_promotion": doc.custom_ready_for_promotion or "",
		"custom_requested_promotion_role": doc.custom_requested_promotion_role or "",
		"custom_promotion_reasons": doc.custom_promotion_reasons or "",
		"custom_promotion_learning_plan": doc.custom_promotion_learning_plan or "",
		"custom_reviewer_promotion_approval": doc.custom_reviewer_promotion_approval or "",
		"custom_reviewer_promotion_remarks": doc.custom_reviewer_promotion_remarks or "",
		"kpis": kpis,
		"learning_requests": learning,
		"perspectives": PERSPECTIVES,
		"designations": designations,
		"state": {
			"is_hr_admin": hr_admin,
			"is_assigned_actor": assigned_actor,
			"is_assigned_leadership": is_assigned_leadership,
			"is_hr_view_only": hr_admin and not assigned_actor,
			"is_expired": expired,
			"deadline": str(deadline) if deadline else "",
			"can_act": can_act,
			"can_calibrate": can_calibrate,
			"can_open_final_report": hr_admin or is_assigned_leadership or bool(current_emp and current_emp in (doc.custom_first_reporting, doc.custom_second_reporting)),
		},
	}


def _apply_stage_payload(doc, payload: dict):
	"""Apply ONLY allowed fields for the document's current stage, updating KPI rows in place by name."""
	stage = doc.custom_pms_stage
	incoming_kpis = payload.get("kpis")

	if stage in ("Goal Setting", "Goal Rejected"):
		if incoming_kpis is not None:
			existing_by_name = {r.name: r for r in (doc.get("custom_pms_kpis") or [])}
			new_rows = []
			for idx, row_in in enumerate(incoming_kpis, start=1):
				target_name = row_in.get("name")
				if target_name and target_name in existing_by_name:
					r = existing_by_name[target_name]
					r.perspective = row_in.get("perspective") or r.perspective
					r.kra = (row_in.get("kra") or "").strip()
					r.kpi_description = (row_in.get("kpi_description") or "").strip()
					r.target_kpi = flt(row_in.get("target_kpi"))
					r.weightage = flt(row_in.get("weightage"))
					r.idx = idx
					new_rows.append(r)
				else:
					new_rows.append(
						doc.append(
							"custom_pms_kpis",
							{
								"perspective": row_in.get("perspective") or "Financial",
								"kra": (row_in.get("kra") or "").strip(),
								"kpi_description": (row_in.get("kpi_description") or "").strip(),
								"target_kpi": flt(row_in.get("target_kpi")),
								"weightage": flt(row_in.get("weightage")),
							},
						)
					)
					new_rows[-1].idx = idx
			doc.set("custom_pms_kpis", new_rows)

	elif stage == "Self Rating":
		if incoming_kpis is not None:
			by_name = {r.get("name"): r for r in incoming_kpis if r.get("name")}
			for row in doc.get("custom_pms_kpis") or []:
				upd = by_name.get(row.name)
				if not upd:
					continue
				raw_actual = upd.get("actual_achievement")
				row.actual_achievement = None if (raw_actual is None or raw_actual == "") else flt(raw_actual)
				row.self_rating = upd.get("self_rating") or ""
				row.employee_justification = (upd.get("employee_justification") or "").strip()
		if "custom_additional_projects" in payload:
			doc.custom_additional_projects = payload.get("custom_additional_projects") or ""
		if "learning_requests" in payload:
			doc.set("custom_learning_requests", [])
			for lr in payload.get("learning_requests") or []:
				topic = (lr.get("topic_or_course") or "").strip()
				if not topic:
					continue
				doc.append(
					"custom_learning_requests",
					{
						"requested_by": "Employee",
						"topic_or_course": topic,
						"where_to_learn": (lr.get("where_to_learn") or "").strip(),
						"how_to_learn": (lr.get("how_to_learn") or "").strip(),
					},
				)

	elif stage == "Pending Review 1":
		if incoming_kpis is not None:
			by_name = {r.get("name"): r for r in incoming_kpis if r.get("name")}
			for row in doc.get("custom_pms_kpis") or []:
				upd = by_name.get(row.name)
				if not upd:
					continue
				row.manager_rating = upd.get("manager_rating") or ""
				row.manager_remarks = (upd.get("manager_remarks") or "").strip()
		for field in (
			"custom_ready_for_promotion",
			"custom_requested_promotion_role",
			"custom_promotion_reasons",
			"custom_promotion_learning_plan",
		):
			if field in payload:
				doc.set(field, payload.get(field) or "")
		if "learning_requests" in payload:
			# Preserve all existing Employee rows verbatim; replace only 1st Reporting Manager recommendations
			emp_rows = [
				r
				for r in (doc.get("custom_learning_requests") or [])
				if (r.requested_by or "Employee") == "Employee"
			]
			doc.set("custom_learning_requests", emp_rows)
			for lr in payload.get("learning_requests") or []:
				if (lr.get("requested_by") or "") != "1st Reporting Manager":
					continue
				topic = (lr.get("topic_or_course") or "").strip()
				if not topic:
					continue
				doc.append(
					"custom_learning_requests",
					{
						"requested_by": "1st Reporting Manager",
						"topic_or_course": topic,
						"where_to_learn": (lr.get("where_to_learn") or "").strip(),
						"how_to_learn": (lr.get("how_to_learn") or "").strip(),
					},
				)

	elif stage == "Pending Review 2":
		if incoming_kpis is not None:
			by_name = {r.get("name"): r for r in incoming_kpis if r.get("name")}
			for row in doc.get("custom_pms_kpis") or []:
				upd = by_name.get(row.name)
				if not upd:
					continue
				row.reviewer_rating = upd.get("reviewer_rating") or ""
				row.reviewer_remarks = (upd.get("reviewer_remarks") or "").strip()
		for field in ("custom_reviewer_promotion_approval", "custom_reviewer_promotion_remarks"):
			if field in payload:
				doc.set(field, payload.get(field) or "")


def _parse_payload(payload) -> dict:
	if not payload:
		return {}
	if isinstance(payload, str):
		return json.loads(payload)
	return dict(payload)


def _assert_dedicated_screen_actor(doc):
	current_emp = get_employee_for_user()
	if not _is_assigned_stage_actor(doc, current_emp):
		frappe.throw(
			_("This action can only be performed by the assigned stage owner. HR Admin has view-only access on this screen."),
			frappe.PermissionError,
		)


@frappe.whitelist()
def save_pms_screen_draft(appraisal_name: str, payload=None) -> dict:
	"""Save allowed inline fields for the current stage via the dedicated PMS screen."""
	doc = frappe.get_doc("Appraisal", appraisal_name)
	_assert_dedicated_screen_actor(doc)
	frappe.has_permission("Appraisal", "write", doc, throw=True)
	_apply_stage_payload(doc, _parse_payload(payload))
	doc.save()
	return get_pms_screen_data(appraisal_name)


@frappe.whitelist()
def run_pms_screen_action(appraisal_name: str, action: str, payload=None, reason: str | None = None) -> dict:
	"""Optionally save draft changes and execute a stage transition action on Appraisal."""
	if action not in VALID_ACTIONS:
		frappe.throw(_("Invalid PMS action: {0}").format(action))

	doc = frappe.get_doc("Appraisal", appraisal_name)
	expected_stages = {
		"submit_goals": ("Goal Setting", "Goal Rejected"),
		"approve_goals": ("Pending Goal Approval",),
		"reject_goals": ("Pending Goal Approval",),
		"submit_self_rating": ("Self Rating",),
		"submit_review_1": ("Pending Review 1",),
		"submit_review_2": ("Pending Review 2",),
		"send_back_to_manager": ("Pending Review 2",),
	}
	allowed = expected_stages.get(action, ())
	if allowed and doc.custom_pms_stage not in allowed:
		frappe.throw(
			_("This action is no longer valid — the appraisal is already in '{0}' stage. Please refresh.").format(
				doc.custom_pms_stage
			),
			frappe.ValidationError,
		)

	_assert_dedicated_screen_actor(doc)
	frappe.has_permission("Appraisal", "write", doc, throw=True)

	data = _parse_payload(payload)
	if data and action in ("submit_goals", "submit_self_rating", "submit_review_1", "submit_review_2"):
		_apply_stage_payload(doc, data)
		doc.save()

	if action == "reject_goals":
		doc.reject_goals(reason or "")
	elif action == "send_back_to_manager":
		doc.send_back_to_manager(reason or "")
	else:
		getattr(doc, action)()

	return get_pms_screen_data(appraisal_name)


@frappe.whitelist()
def calibrate_final_rating(appraisal_name: str, new_score: float, remark: str) -> dict:
	"""Inline Stage 6 (Final Calibration) edit by assigned Leadership, reusing edit_final_rating guards."""
	from hrms_custom.hrms_custom.report.final_kra_report.final_kra_report import edit_final_rating

	edit_final_rating(appraisal_name, new_score, remark)
	return get_pms_screen_data(appraisal_name)
