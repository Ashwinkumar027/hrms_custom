import frappe
from frappe import _
from frappe.utils import flt, getdate, today

DEFAULT_GRADE_SCALE = [
	{"grade": "A", "min_score": 4.50, "max_score": 5.00, "description": "Outstanding"},
	{"grade": "B", "min_score": 3.50, "max_score": 4.49, "description": "Exceeds Expectations"},
	{"grade": "C", "min_score": 2.50, "max_score": 3.49, "description": "Meets Expectations"},
	{"grade": "D", "min_score": 1.50, "max_score": 2.49, "description": "Needs Improvement"},
	{"grade": "E", "min_score": 0.00, "max_score": 1.49, "description": "Unsatisfactory"},
]

STAGE_DEADLINE_MAP = {
	"Goal Setting": ("custom_ext_goal_setting_deadline", "custom_goal_setting_deadline"),
	"Goal Rejected": ("custom_ext_goal_setting_deadline", "custom_goal_setting_deadline"),
	"Pending Goal Approval": ("custom_ext_goal_approval_deadline", "custom_goal_approval_deadline"),
	"Self Rating": ("custom_ext_self_rating_deadline", "custom_self_rating_deadline"),
	"Pending Review 1": ("custom_ext_review_1_deadline", "custom_review_1_deadline"),
	"Pending Review 2": ("custom_ext_review_2_deadline", "custom_review_2_deadline"),
	"Final Calibration": ("custom_ext_final_report_edit_deadline", "custom_final_report_edit_deadline"),
}


def is_hr_admin(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	roles = frappe.get_roles(user)
	return "System Manager" in roles or "HR Manager" in roles


def get_employee_for_user(user: str | None = None) -> str | None:
	user = user or frappe.session.user
	return frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")


def get_reporting_chain(employee: str) -> tuple[str | None, str | None]:
	"""Return (first_reporting, second_reporting) employee IDs for the given employee."""
	if not employee:
		return None, None
	first = frappe.db.get_value("Employee", employee, "reports_to") or None
	if first == employee:
		first = None
	second = None
	if first:
		candidate = frappe.db.get_value("Employee", first, "reports_to") or None
		if candidate and candidate != employee and candidate != first:
			second = candidate
	return first, second


def resolve_leadership_approver(employee: str) -> str | None:
	"""Walk up reports_to chain to find nearest ancestor with PMS Final Approver role, else topmost ancestor."""
	if not employee:
		return None

	visited = {employee}
	cur = frappe.db.get_value("Employee", employee, "reports_to") or None
	topmost = None

	while cur and cur not in visited:
		visited.add(cur)
		topmost = cur
		user_id = frappe.db.get_value("Employee", cur, "user_id")
		if user_id and "PMS Final Approver" in frappe.get_roles(user_id):
			return cur
		cur = frappe.db.get_value("Employee", cur, "reports_to") or None

	return topmost


def get_full_pms_reviewers(employee: str) -> tuple[str | None, str | None, str | None]:
	"""Return (first_reporting, second_reporting, leadership_approver) for an employee."""
	first, second = get_reporting_chain(employee)
	leadership = resolve_leadership_approver(employee)
	return first, second, leadership


def clamp_pms_score(val: float) -> float:
	"""Round score to 2 decimals and clamp strictly within [0.00, 5.00]."""
	return max(0.0, min(5.0, flt(val, 2)))


def format_kpi_rating_slabs(target_kpi: float) -> str:
	"""Return human-readable 1-5 rating slabs dividing target_kpi into 20% bands."""
	t = flt(target_kpi)
	if t <= 0:
		return ""
	b1 = flt(t * 0.20, 2)
	b2 = flt(t * 0.40, 2)
	b3 = flt(t * 0.60, 2)
	b4 = flt(t * 0.80, 2)
	return (
		f"1: 0–{b1:g} (≤20%) | "
		f"2: >{b1:g}–{b2:g} (21–40%) | "
		f"3: >{b2:g}–{b3:g} (41–60%) | "
		f"4: >{b3:g}–{b4:g} (61–80%) | "
		f"5: >{b4:g}–{t:g}+ (>80%)"
	)


def suggest_rating_from_actual(target_kpi: float, actual: float) -> str:
	"""Suggest 1-5 rating string based on actual / target_kpi ratio."""
	t = flt(target_kpi)
	if t <= 0:
		return ""
	pct = (flt(actual) / t) * 100.0
	if pct <= 20.0:
		return "1"
	if pct <= 40.0:
		return "2"
	if pct <= 60.0:
		return "3"
	if pct <= 80.0:
		return "4"
	return "5"


def resolve_grade_for_score(cycle_name: str, score: float) -> str:
	"""Resolve alphabet grade from the Appraisal Cycle's PMS Grade Scale table."""
	if not cycle_name:
		return ""
	score_val = flt(score, 2)
	scales = frappe.get_all(
		"PMS Grade Scale",
		filters={"parent": cycle_name, "parenttype": "Appraisal Cycle"},
		fields=["grade", "min_score", "max_score"],
		order_by="min_score desc",
	)
	if not scales:
		scales = DEFAULT_GRADE_SCALE

	for row in scales:
		if flt(row["min_score"], 2) <= score_val <= flt(row["max_score"], 2):
			return row["grade"]

	# Fallback to nearest boundary if score falls between rounding gaps
	sorted_scales = sorted(scales, key=lambda r: flt(r["min_score"]), reverse=True)
	for row in sorted_scales:
		if score_val >= flt(row["min_score"], 2):
			return row["grade"]
	return sorted_scales[-1]["grade"] if sorted_scales else ""


def get_effective_stage_deadline(appraisal_doc, stage: str | None = None):
	"""Return effective deadline Date for the appraisal's current (or given) PMS stage."""
	stage = stage or getattr(appraisal_doc, "custom_pms_stage", None)
	mapping = STAGE_DEADLINE_MAP.get(stage)
	if not mapping:
		return None

	ext_field, cycle_field = mapping
	if ext_field and appraisal_doc.get(ext_field):
		return getdate(appraisal_doc.get(ext_field))

	if appraisal_doc.get("appraisal_cycle") and cycle_field:
		cycle_date = frappe.db.get_value("Appraisal Cycle", appraisal_doc.appraisal_cycle, cycle_field)
		if cycle_date:
			return getdate(cycle_date)

	return None


def is_stage_expired(appraisal_doc, stage: str | None = None) -> bool:
	deadline = get_effective_stage_deadline(appraisal_doc, stage)
	if not deadline:
		return False
	return getdate(today()) > deadline


def is_employee_in_subtree(manager_emp: str, target_emp: str, include_self: bool = False) -> bool:
	"""Check if target_emp falls inside manager_emp's nested-set (lft/rgt) reporting tree."""
	if not manager_emp or not target_emp:
		return False
	if manager_emp == target_emp:
		return include_self

	mgr = frappe.db.get_value("Employee", manager_emp, ["lft", "rgt"], as_dict=True)
	tgt = frappe.db.get_value("Employee", target_emp, ["lft", "rgt"], as_dict=True)
	if not mgr or not tgt or not mgr.lft or not mgr.rgt or not tgt.lft or not tgt.rgt:
		return False
	return mgr.lft < tgt.lft and tgt.rgt < mgr.rgt
