import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.permissions import add_permission, update_permission_property

PMS_STAGE_OPTIONS = "\n".join(
	[
		"Goal Setting",
		"Pending Goal Approval",
		"Goal Rejected",
		"Self Rating",
		"Pending Review 1",
		"Pending Review 2",
		"Final Calibration",
		"Completed",
	]
)


def execute():
	_ensure_roles()
	_cleanup_obsolete_fields()
	_create_pms_custom_fields()
	_backfill_cycle_period_labels()
	_apply_property_setters()
	_ensure_appraisal_permissions()
	_ensure_pms_print_format()
	frappe.clear_cache(doctype="Appraisal Cycle")
	frappe.clear_cache(doctype="Appraisee")
	frappe.clear_cache(doctype="Appraisal")


def _backfill_cycle_period_labels():
	mapping = {
		"Q1": "Q1 (Apr - Jun)",
		"Q2": "Q2 (Jul - Sep)",
		"Q3": "Q3 (Oct - Dec)",
		"Q4": "Q4 (Jan - Mar)",
		"H1": "H1 (Apr - Sep)",
		"H2": "H2 (Oct - Mar)",
		"FY": "FY (Apr - Mar)",
	}
	if not frappe.db.has_column("Appraisal Cycle", "custom_cycle_period"):
		return
	for old_val, new_val in mapping.items():
		frappe.db.sql(
			"UPDATE `tabAppraisal Cycle` SET custom_cycle_period = %s WHERE custom_cycle_period = %s",
			(new_val, old_val),
		)


def _cleanup_obsolete_fields():
	for cf_name in (
		"Appraisal Cycle-custom_financial_weightage",
		"Appraisal Cycle-custom_other_perspectives_weightage",
		"Appraisal Cycle-custom_pms_scoring_cb",
	):
		if frappe.db.exists("Custom Field", cf_name):
			frappe.delete_doc("Custom Field", cf_name, force=True, ignore_permissions=True)


def _ensure_roles():
	if not frappe.db.exists("Role", "PMS Final Approver"):
		frappe.get_doc(
			{
				"doctype": "Role",
				"role_name": "PMS Final Approver",
				"desk_access": 1,
			}
		).insert(ignore_permissions=True)


def _create_pms_custom_fields():
	custom_fields = {
		"Appraisal Cycle": [
			{
				"fieldname": "custom_pms_enabled",
				"label": "Enable Custom PMS Workflow",
				"fieldtype": "Check",
				"default": "1",
				"insert_after": "status",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_cycle_frequency",
				"label": "Cycle Frequency",
				"fieldtype": "Select",
				"options": "\nQuarterly (4/Year)\nHalf-Yearly (2/Year)\nAnnual (1/Year)",
				"default": "Quarterly (4/Year)",
				"insert_after": "custom_pms_enabled",
				"depends_on": "eval:doc.custom_pms_enabled",
				"mandatory_depends_on": "eval:doc.custom_pms_enabled",
				"in_list_view": 1,
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_cycle_period",
				"label": "Cycle Period",
				"fieldtype": "Select",
				"options": "\nQ1 (Apr - Jun)\nQ2 (Jul - Sep)\nQ3 (Oct - Dec)\nQ4 (Jan - Mar)\nH1 (Apr - Sep)\nH2 (Oct - Mar)\nFY (Apr - Mar)",
				"insert_after": "custom_cycle_frequency",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_pms_deadlines_section",
				"label": "PMS Stage Deadlines & Escalation",
				"fieldtype": "Section Break",
				"insert_after": "end_date",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_goal_setting_deadline",
				"label": "1. Employee Goal Setting Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_pms_deadlines_section",
				"mandatory_depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_goal_approval_deadline",
				"label": "2. Goal Approval (Appraiser) Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_goal_setting_deadline",
				"mandatory_depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_self_rating_deadline",
				"label": "3. Employee Self-Rating Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_goal_approval_deadline",
				"mandatory_depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_review_1_deadline",
				"label": "4. Appraiser Review Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_self_rating_deadline",
				"mandatory_depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_pms_deadlines_cb",
				"fieldtype": "Column Break",
				"insert_after": "custom_review_1_deadline",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_review_2_deadline",
				"label": "5. Reviewer Review Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_pms_deadlines_cb",
				"mandatory_depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_final_report_edit_deadline",
				"label": "6. Final Report Editing Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_review_2_deadline",
				"mandatory_depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_final_results_email_date",
				"label": "7. Final Results Email Date",
				"fieldtype": "Date",
				"insert_after": "custom_final_report_edit_deadline",
				"mandatory_depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_escalation_days",
				"label": "Escalation Trigger (Days Overdue)",
				"fieldtype": "Int",
				"default": "3",
				"insert_after": "custom_final_results_email_date",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_pms_scoring_section",
				"label": "PMS Grade Scale & Dispatch",
				"fieldtype": "Section Break",
				"insert_after": "custom_escalation_days",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_results_dispatched",
				"label": "Final Results Dispatched",
				"fieldtype": "Check",
				"default": "0",
				"read_only": 1,
				"insert_after": "custom_pms_scoring_section",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_grade_scale_sb",
				"fieldtype": "Section Break",
				"insert_after": "custom_results_dispatched",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_grade_scale",
				"label": "PMS Grade Scale (Alphabet Mapping)",
				"fieldtype": "Table",
				"options": "PMS Grade Scale",
				"insert_after": "custom_grade_scale_sb",
				"module": "HRMS custom",
			},
		],
		"Appraisee": [
			{
				"fieldname": "custom_first_reporting",
				"label": "Appraiser",
				"fieldtype": "Link",
				"options": "Employee",
				"in_list_view": 1,
				"ignore_user_permissions": 1,
				"insert_after": "designation",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_second_reporting",
				"label": "Reviewer",
				"fieldtype": "Link",
				"options": "Employee",
				"in_list_view": 1,
				"ignore_user_permissions": 1,
				"insert_after": "custom_first_reporting",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_leadership_approver",
				"label": "Leadership (Final Report Editor)",
				"fieldtype": "Link",
				"options": "Employee",
				"in_list_view": 1,
				"ignore_user_permissions": 1,
				"insert_after": "custom_second_reporting",
				"module": "HRMS custom",
			},
		],
		"Appraisal": [
			{
				"fieldname": "custom_pms_enabled",
				"label": "Custom PMS Enabled",
				"fieldtype": "Check",
				"default": "0",
				"read_only": 1,
				"fetch_from": "appraisal_cycle.custom_pms_enabled",
				"insert_after": "appraisal_cycle",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_pms_stage",
				"label": "PMS Stage",
				"fieldtype": "Select",
				"options": PMS_STAGE_OPTIONS,
				"default": "Goal Setting",
				"read_only": 1,
				"in_list_view": 1,
				"in_standard_filter": 1,
				"insert_after": "custom_pms_enabled",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_first_reporting",
				"label": "Appraiser",
				"fieldtype": "Link",
				"options": "Employee",
				"read_only": 1,
				"ignore_user_permissions": 1,
				"insert_after": "designation",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_second_reporting",
				"label": "Reviewer",
				"fieldtype": "Link",
				"options": "Employee",
				"read_only": 1,
				"ignore_user_permissions": 1,
				"insert_after": "custom_first_reporting",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_leadership_approver",
				"label": "Leadership (Final Report Editor)",
				"fieldtype": "Link",
				"options": "Employee",
				"read_only": 1,
				"ignore_user_permissions": 1,
				"insert_after": "custom_second_reporting",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_goals_locked",
				"label": "Goals Locked",
				"fieldtype": "Check",
				"default": "0",
				"read_only": 1,
				"insert_after": "custom_pms_stage",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_goal_rejection_reason",
				"label": "Goal Rejection / Send-Back Remarks",
				"fieldtype": "Small Text",
				"read_only": 1,
				"insert_after": "custom_goals_locked",
				"depends_on": "eval:doc.custom_pms_enabled && doc.custom_goal_rejection_reason",
				"module": "HRMS custom",
			},
			# Summary Scores on Overview Tab
			{
				"fieldname": "custom_pms_scores_section",
				"label": "PMS Performance Summary",
				"fieldtype": "Section Break",
				"insert_after": "final_score",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_employee_kra_score",
				"label": "Employee Self KRA Score (Out of 5)",
				"fieldtype": "Float",
				"precision": "2",
				"read_only": 1,
				"insert_after": "custom_pms_scores_section",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_manager_kra_score",
				"label": "Appraiser KRA Score (Out of 5)",
				"fieldtype": "Float",
				"precision": "2",
				"read_only": 1,
				"insert_after": "custom_employee_kra_score",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_reviewer_kra_score",
				"label": "Reviewer KRA Score (Out of 5)",
				"fieldtype": "Float",
				"precision": "2",
				"read_only": 1,
				"insert_after": "custom_manager_kra_score",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_pms_scores_cb",
				"fieldtype": "Column Break",
				"insert_after": "custom_reviewer_kra_score",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_final_kra_score",
				"label": "Final KRA Score (Out of 5)",
				"fieldtype": "Float",
				"precision": "2",
				"read_only": 1,
				"in_list_view": 1,
				"insert_after": "custom_pms_scores_cb",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_final_grade",
				"label": "Final Performance Grade",
				"fieldtype": "Data",
				"read_only": 1,
				"in_list_view": 1,
				"insert_after": "custom_final_kra_score",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_final_edited_by",
				"label": "Final Score Edited By",
				"fieldtype": "Link",
				"options": "User",
				"read_only": 1,
				"insert_after": "custom_final_grade",
				"depends_on": "eval:doc.custom_final_edited_by",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_final_edit_remark",
				"label": "Final Score Calibration Remark",
				"fieldtype": "Small Text",
				"read_only": 1,
				"insert_after": "custom_final_edited_by",
				"depends_on": "eval:doc.custom_final_edit_remark",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_result_email_sent",
				"label": "Final Result Email Sent",
				"fieldtype": "Check",
				"default": "0",
				"read_only": 1,
				"insert_after": "custom_final_edit_remark",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_expiry_notified_stage",
				"label": "Expiry Notified Stage",
				"fieldtype": "Data",
				"read_only": 1,
				"hidden": 1,
				"insert_after": "custom_result_email_sent",
				"module": "HRMS custom",
			},
			# Collapsible Per-Employee Deadline Overrides on Overview Tab (HR Admin / System Manager)
			{
				"fieldname": "custom_deadline_overrides_sb",
				"label": "HR Individual Deadline Extensions",
				"fieldtype": "Section Break",
				"collapsible": 1,
				"insert_after": "custom_expiry_notified_stage",
				"depends_on": "eval:doc.custom_pms_enabled && (frappe.user.has_role('HR Manager') || frappe.user.has_role('System Manager'))",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_ext_goal_setting_deadline",
				"label": "Extended Goal Setting Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_deadline_overrides_sb",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_ext_goal_approval_deadline",
				"label": "Extended Goal Approval Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_ext_goal_setting_deadline",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_ext_self_rating_deadline",
				"label": "Extended Self-Rating Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_ext_goal_approval_deadline",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_deadline_overrides_cb",
				"fieldtype": "Column Break",
				"insert_after": "custom_ext_self_rating_deadline",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_ext_review_1_deadline",
				"label": "Extended Appraiser Review Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_deadline_overrides_cb",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_ext_review_2_deadline",
				"label": "Extended Reviewer Review Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_ext_review_1_deadline",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_ext_final_report_edit_deadline",
				"label": "Extended Final Report Editing Deadline",
				"fieldtype": "Date",
				"insert_after": "custom_ext_review_2_deadline",
				"module": "HRMS custom",
			},
			# Tab: PMS Goals & Ratings (Screens 2, 3, 4, 5, 6)
			{
				"fieldname": "custom_pms_tab",
				"label": "PMS Goals & Ratings",
				"fieldtype": "Tab Break",
				"insert_after": "custom_ext_final_report_edit_deadline",
				"depends_on": "eval:doc.custom_pms_enabled",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_pms_banner_html",
				"label": "PMS Stage Info",
				"fieldtype": "HTML",
				"insert_after": "custom_pms_tab",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_pms_kpis",
				"label": "KRAs & KPIs (Total Weightage = 100%)",
				"fieldtype": "Table",
				"options": "PMS KPI Row",
				"insert_after": "custom_pms_banner_html",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_additional_projects_sb",
				"label": "Additional Projects & Learning",
				"fieldtype": "Section Break",
				"insert_after": "custom_pms_kpis",
				"depends_on": "eval:doc.custom_pms_enabled && doc.custom_goals_locked",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_additional_projects",
				"label": "Additional Projects Taken Up",
				"fieldtype": "Text Editor",
				"insert_after": "custom_additional_projects_sb",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_learning_requests",
				"label": "Learning & Course Recommendations",
				"fieldtype": "Table",
				"options": "PMS Learning Request",
				"insert_after": "custom_additional_projects",
				"module": "HRMS custom",
			},
			# Tab: Promotion & Review Decisions (Screens 5 & 6)
			{
				"fieldname": "custom_promotion_tab",
				"label": "Promotion & Review",
				"fieldtype": "Tab Break",
				"insert_after": "custom_learning_requests",
				"depends_on": "eval:doc.custom_pms_enabled && ['Pending Review 1','Pending Review 2','Final Calibration','Completed'].includes(doc.custom_pms_stage)",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_ready_for_promotion",
				"label": "Recommend for Promotion? (Appraiser)",
				"fieldtype": "Select",
				"options": "\nYes\nNo",
				"insert_after": "custom_promotion_tab",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_requested_promotion_role",
				"label": "Requested Promotion Role (Designation)",
				"fieldtype": "Link",
				"options": "Designation",
				"insert_after": "custom_ready_for_promotion",
				"depends_on": "eval:doc.custom_ready_for_promotion=='Yes'",
				"mandatory_depends_on": "eval:doc.custom_ready_for_promotion=='Yes'",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_promotion_reasons",
				"label": "Promotion Reasons",
				"fieldtype": "Small Text",
				"insert_after": "custom_requested_promotion_role",
				"depends_on": "eval:doc.custom_ready_for_promotion=='Yes'",
				"mandatory_depends_on": "eval:doc.custom_ready_for_promotion=='Yes'",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_promotion_learning_plan",
				"label": "What the Employee Should Learn",
				"fieldtype": "Small Text",
				"insert_after": "custom_promotion_reasons",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_promotion_cb",
				"fieldtype": "Column Break",
				"insert_after": "custom_promotion_learning_plan",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_reviewer_promotion_approval",
				"label": "Reviewer Promotion Approval",
				"fieldtype": "Select",
				"options": "\nApproved\nRejected",
				"insert_after": "custom_promotion_cb",
				"depends_on": "eval:doc.custom_ready_for_promotion=='Yes'",
				"module": "HRMS custom",
			},
			{
				"fieldname": "custom_reviewer_promotion_remarks",
				"label": "Reviewer Promotion Remarks",
				"fieldtype": "Small Text",
				"insert_after": "custom_reviewer_promotion_approval",
				"depends_on": "eval:doc.custom_ready_for_promotion=='Yes'",
				"module": "HRMS custom",
			},
		],
	}

	create_custom_fields(custom_fields, update=True)


def _apply_property_setters():
	# Make Appraisal Template optional when Custom PMS is enabled
	make_property_setter(
		"Appraisal",
		"appraisal_template",
		"mandatory_depends_on",
		"eval:!doc.__islocal && !doc.custom_pms_enabled",
		"Data",
		validate_fields_for_doctype=False,
	)

	# Allow permission_query_conditions + has_permission to govern subordinate visibility
	make_property_setter(
		"Appraisal",
		"employee",
		"ignore_user_permissions",
		1,
		"Check",
		validate_fields_for_doctype=False,
	)

	# Hide legacy HRMS tabs & inner legacy KRA/Goals fields when Custom PMS is enabled
	for fieldname in (
		"kra_tab",
		"appraisal_template",
		"rate_goals_manually",
		"section_break_kras",
		"appraisal_kra",
		"goal_score_percentage",
		"section_break_goals",
		"goals",
		"remarks",
		"total_section",
		"total_score",
		"feedback_tab",
		"self_appraisal_tab",
	):
		make_property_setter(
			"Appraisal",
			fieldname,
			"depends_on",
			"eval:!doc.custom_pms_enabled",
			"Data",
			validate_fields_for_doctype=False,
		)

	# Hide legacy Settings & Filters on Appraisal Cycle when Custom PMS is enabled
	for sec in ("filters_section", "settings_section", "calculate_final_score_based_on_formula"):
		make_property_setter(
			"Appraisal Cycle",
			sec,
			"depends_on",
			"eval:!doc.custom_pms_enabled",
			"Data",
			validate_fields_for_doctype=False,
		)

	# Hide unused columns from Appraisee grid via Property Setters so header & rows always match
	for fname in ("appraisal_template", "branch", "department", "designation"):
		make_property_setter(
			"Appraisee",
			fname,
			"in_list_view",
			0,
			"Check",
			validate_fields_for_doctype=False,
		)
	for fname, cols in (
		("employee", 2),
		("employee_name", 2),
		("custom_first_reporting", 2),
		("custom_second_reporting", 2),
		("custom_leadership_approver", 2),
	):
		make_property_setter(
			"Appraisee",
			fname,
			"columns",
			cols,
			"Int",
			validate_fields_for_doctype=False,
		)

	# Set default Print Format for Appraisal to Aionion HR Appraisal Summary
	make_property_setter(
		"Appraisal",
		None,
		"default_print_format",
		"Aionion HR Appraisal Summary",
		"Data",
		for_doctype=True,
		validate_fields_for_doctype=False,
	)


def _ensure_appraisal_permissions():
	for role in ("Employee", "PMS Final Approver"):
		if not frappe.db.exists("Custom DocPerm", {"parent": "Appraisal", "role": role, "permlevel": 0}):
			add_permission("Appraisal", role, 0)
		update_permission_property("Appraisal", role, 0, "read", 1)
		update_permission_property("Appraisal", role, 0, "write", 1)
		update_permission_property("Appraisal", role, 0, "create", 0)
		update_permission_property("Appraisal", role, 0, "if_owner", 0)


def _ensure_pms_print_format():
	pf_name = "Aionion HR Appraisal Summary"
	html = """
<style>
	.aionion-pms-pdf { font-family: Arial, Helvetica, sans-serif; color: #1f2937; font-size: 10.5px; line-height: 1.4; }
	.aionion-pms-header { border-bottom: 2px solid #0f2942; padding-bottom: 8px; margin-bottom: 12px; display: flex; justify-content: space-between; align-items: flex-end; }
	.aionion-pms-title { font-size: 16px; font-weight: 700; color: #0f2942; margin: 0; }
	.aionion-pms-subtitle { font-size: 11px; color: #4b5563; margin-top: 2px; }
	.aionion-pms-badge { display: inline-block; padding: 3px 8px; border-radius: 4px; background: #e0f2fe; color: #075985; font-weight: 700; font-size: 10px; }
	.aionion-pms-section { font-size: 12px; font-weight: 700; color: #0f2942; margin: 14px 0 6px; padding-bottom: 3px; border-bottom: 1px solid #cbd5e1; }
	.aionion-pms-grid { width: 100%; border-collapse: collapse; margin-bottom: 10px; }
	.aionion-pms-grid td { padding: 4px 6px; border: 1px solid #e2e8f0; vertical-align: top; }
	.aionion-pms-grid td.lbl { background: #f8fafc; font-weight: 700; width: 18%; color: #334155; }
	.aionion-pms-scores { width: 100%; border-collapse: collapse; margin-bottom: 10px; }
	.aionion-pms-scores th, .aionion-pms-scores td { border: 1px solid #cbd5e1; padding: 6px; text-align: center; }
	.aionion-pms-scores th { background: #0f2942; color: #ffffff; font-size: 10px; }
	.aionion-pms-final { background: #ecfdf5; font-weight: 700; color: #065f46; font-size: 12px; }
	.aionion-pms-table { width: 100%; border-collapse: collapse; margin-bottom: 10px; table-layout: fixed; }
	.aionion-pms-table th, .aionion-pms-table td { border: 1px solid #cbd5e1; padding: 5px; vertical-align: top; word-wrap: break-word; }
	.aionion-pms-table th { background: #f1f5f9; color: #0f2942; font-size: 9.5px; text-align: left; }
	.aionion-pms-note { background: #fffbeb; border: 1px solid #fde68a; padding: 6px 8px; border-radius: 4px; margin-bottom: 10px; }
	.aionion-pms-footer { margin-top: 16px; padding-top: 6px; border-top: 1px solid #cbd5e1; font-size: 9px; color: #64748b; display: flex; justify-content: space-between; }
</style>
<div class="aionion-pms-pdf">
	<div class="aionion-pms-header">
		<div>
			<div class="aionion-pms-title">Aionion HR — Performance Appraisal Summary</div>
			<div class="aionion-pms-subtitle">Cycle: <b>{{ (doc.appraisal_cycle or '') | e }}</b> &nbsp;|&nbsp; Appraisal ID: <b>{{ doc.name | e }}</b></div>
		</div>
		<div>
			<span class="aionion-pms-badge">{{ (doc.custom_pms_stage or 'Goal Setting') | e }}</span>
		</div>
	</div>

	<table class="aionion-pms-grid">
		<tr>
			<td class="lbl">Employee</td>
			<td>{{ (doc.employee_name or '') | e }} ({{ (doc.employee or '') | e }})</td>
			<td class="lbl">Company</td>
			<td>{{ (doc.company or '') | e }}</td>
		</tr>
		<tr>
			<td class="lbl">Designation</td>
			<td>{{ (doc.designation or '-') | e }}</td>
			<td class="lbl">Department</td>
			<td>{{ (doc.department or '-') | e }}</td>
		</tr>
		<tr>
			<td class="lbl">Appraisal Period</td>
			<td>{{ frappe.utils.formatdate(doc.start_date) if doc.start_date else '-' }} to {{ frappe.utils.formatdate(doc.end_date) if doc.end_date else '-' }}</td>
			<td class="lbl">Appraiser</td>
			<td>{{ (doc.custom_first_reporting or '-') | e }}</td>
		</tr>
		<tr>
			<td class="lbl">Reviewer</td>
			<td>{{ (doc.custom_second_reporting or '-') | e }}</td>
			<td class="lbl">Leadership Editor</td>
			<td>{{ (doc.custom_leadership_approver or '-') | e }}</td>
		</tr>
	</table>

	<div class="aionion-pms-section">Executive Score Summary</div>
	<table class="aionion-pms-scores">
		<thead>
			<tr>
				<th>Employee Self Score</th>
				<th>Appraiser Score</th>
				<th>Reviewer Score</th>
				<th>Final KRA Score (Out of 5)</th>
				<th>Final Performance Grade</th>
			</tr>
		</thead>
		<tbody>
			<tr>
				<td>{{ "%.2f"|format(doc.custom_employee_kra_score or 0) }}</td>
				<td>{{ "%.2f"|format(doc.custom_manager_kra_score or 0) }}</td>
				<td>{{ "%.2f"|format(doc.custom_reviewer_kra_score or 0) }}</td>
				<td class="aionion-pms-final">{{ "%.2f"|format(doc.custom_final_kra_score or 0) }}</td>
				<td class="aionion-pms-final">{{ (doc.custom_final_grade or '-') | e }}</td>
			</tr>
		</tbody>
	</table>

	{% if doc.custom_final_edited_by %}
	<div class="aionion-pms-note">
		<b>Leadership Calibration Applied:</b> Edited by <b>{{ doc.custom_final_edited_by | e }}</b>
		{% if doc.custom_final_edit_remark %}<br><b>Calibration Remark:</b> {{ doc.custom_final_edit_remark | e }}{% endif %}
	</div>
	{% endif %}

	<div class="aionion-pms-section">KRA &amp; KPI Evaluation Details</div>
	<table class="aionion-pms-table">
		<thead>
			<tr>
				<th style="width:12%;white-space:nowrap;">Perspective</th>
				<th style="width:16%;">KRA / KPI</th>
				<th style="width:8%;white-space:nowrap;text-align:right;">Target</th>
				<th style="width:7%;white-space:nowrap;text-align:right;">Wt %</th>
				<th style="width:8%;white-space:nowrap;text-align:right;">Actual</th>
				<th style="width:17%;">Self Rating &amp; Justification</th>
				<th style="width:16%;">Appraiser Rating &amp; Remarks</th>
				<th style="width:16%;">Reviewer Rating &amp; Remarks</th>
			</tr>
		</thead>
		<tbody>
			{% for row in (doc.custom_pms_kpis or []) %}
			<tr>
				<td>{{ (row.perspective or '') | e }}</td>
				<td>
					<b>{{ (row.kra or '') | e }}</b><br>
					<span>{{ (row.kpi_description or '') | e }}</span>
				</td>
				<td style="white-space:nowrap;text-align:right;">{{ "%g"|format(row.target_kpi or 0) }}</td>
				<td style="white-space:nowrap;text-align:right;">{{ "%g"|format(row.weightage or 0) }}%</td>
				<td style="white-space:nowrap;text-align:right;">{{ "%g"|format(row.actual_achievement) if row.actual_achievement is not none else '-' }}</td>
				<td>
					<b>Rating: {{ (row.self_rating or '-') | e }}</b>
					{% if row.employee_justification %}<br>{{ row.employee_justification | e }}{% endif %}
				</td>
				<td>
					<b>Rating: {{ (row.manager_rating or '-') | e }}</b>
					{% if row.manager_remarks %}<br>{{ row.manager_remarks | e }}{% endif %}
				</td>
				<td>
					<b>Rating: {{ (row.reviewer_rating or '-') | e }}</b>
					{% if row.reviewer_remarks %}<br>{{ row.reviewer_remarks | e }}{% endif %}
				</td>
			</tr>
			{% endfor %}
		</tbody>
	</table>

	{% set add_proj = frappe.utils.strip_html(doc.custom_additional_projects or '') | trim %}
	{% if add_proj %}
	<div class="aionion-pms-section">Additional Projects Taken Up</div>
	<div style="border:1px solid #e2e8f0;padding:6px 8px;margin-bottom:10px;">{{ add_proj | e }}</div>
	{% endif %}

	{% if doc.custom_learning_requests %}
	<div class="aionion-pms-section">Learning &amp; Course Recommendations</div>
	<table class="aionion-pms-table">
		<thead>
			<tr>
				<th style="width:20%;">Requested By</th>
				<th style="width:30%;">What to Learn / Course</th>
				<th style="width:22%;">Where (Platform / LMS)</th>
				<th style="width:28%;">How / Course Details</th>
			</tr>
		</thead>
		<tbody>
			{% for lr in doc.custom_learning_requests %}
			<tr>
				<td>{{ (lr.requested_by or '') | e }}</td>
				<td>{{ (lr.topic_or_course or '') | e }}</td>
				<td>{{ (lr.where_to_learn or '-') | e }}</td>
				<td>{{ (lr.how_to_learn or '-') | e }}</td>
			</tr>
			{% endfor %}
		</tbody>
	</table>
	{% endif %}

	{% if doc.custom_ready_for_promotion %}
	<div class="aionion-pms-section">Promotion Recommendation &amp; Decision</div>
	<table class="aionion-pms-grid">
		<tr>
			<td class="lbl">Recommend for Promotion?</td>
			<td>{{ doc.custom_ready_for_promotion | e }}</td>
			<td class="lbl">Requested Role</td>
			<td>{{ (doc.custom_requested_promotion_role or '-') | e }}</td>
		</tr>
		<tr>
			<td class="lbl">Promotion Reasons</td>
			<td>{{ (doc.custom_promotion_reasons or '-') | e }}</td>
			<td class="lbl">Development Plan</td>
			<td>{{ (doc.custom_promotion_learning_plan or '-') | e }}</td>
		</tr>
		<tr>
			<td class="lbl">Reviewer Approval</td>
			<td>{{ (doc.custom_reviewer_promotion_approval or '-') | e }}</td>
			<td class="lbl">Reviewer Remarks</td>
			<td>{{ (doc.custom_reviewer_promotion_remarks or '-') | e }}</td>
		</tr>
	</table>
	{% endif %}

	<div class="aionion-pms-footer">
		<span>Generated from Aionion HR Performance Management System</span>
		<span>Printed on {{ frappe.utils.formatdate(frappe.utils.nowdate()) }}</span>
	</div>
</div>
	""".strip()

	if frappe.db.exists("Print Format", pf_name):
		pf = frappe.get_doc("Print Format", pf_name)
	else:
		pf = frappe.new_doc("Print Format")
		pf.name = pf_name

	pf.doc_type = "Appraisal"
	pf.module = "HRMS custom"
	pf.standard = "No"
	pf.custom_format = 1
	pf.print_format_type = "Jinja"
	pf.disabled = 0
	pf.html = html
	pf.save(ignore_permissions=True)
