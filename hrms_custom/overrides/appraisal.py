import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, today

from hrms.hr.doctype.appraisal.appraisal import Appraisal
from hrms.hr.doctype.appraisal_cycle.appraisal_cycle import validate_active_appraisal_cycle
from hrms.hr.utils import validate_active_employee

from hrms_custom.hrms_custom.utils.pms_notifications import (
	send_calibration_ready_email,
	send_goals_approved_email,
	send_goals_rejected_email,
	send_goals_submitted_email,
	send_review_1_submitted_email,
	send_review_2_sent_back_email,
	send_self_rating_submitted_email,
)
from hrms_custom.hrms_custom.utils.pms_utils import (
	clamp_pms_score,
	format_kpi_rating_slabs,
	get_effective_stage_deadline,
	get_employee_for_user,
	get_full_pms_reviewers,
	is_hr_admin,
	is_stage_expired,
	resolve_grade_for_score,
)

LOCKED_KPI_FIELDS = ("perspective", "kra", "kpi_description", "target_kpi", "weightage")

SYSTEM_CONTROLLED_FIELDS = (
	"custom_pms_stage",
	"custom_goals_locked",
	"custom_goal_rejection_reason",
	"custom_first_reporting",
	"custom_second_reporting",
	"custom_leadership_approver",
	"custom_employee_kra_score",
	"custom_manager_kra_score",
	"custom_reviewer_kra_score",
	"custom_final_kra_score",
	"custom_final_grade",
	"custom_final_edited_by",
	"custom_final_edit_remark",
	"custom_result_email_sent",
	"custom_expiry_notified_stage",
)

PROMOTION_MGR_FIELDS = (
	"custom_ready_for_promotion",
	"custom_requested_promotion_role",
	"custom_promotion_reasons",
	"custom_promotion_learning_plan",
)

PROMOTION_REV_FIELDS = (
	"custom_reviewer_promotion_approval",
	"custom_reviewer_promotion_remarks",
)


class CustomAppraisal(Appraisal):
	def validate(self):
		if not self._is_pms_enabled():
			return super().validate()

		validate_active_employee(self.employee)
		emp_status = frappe.db.get_value("Employee", self.employee, "status")
		if emp_status and emp_status != "Active":
			frappe.throw(
				_("Transactions cannot be modified for a non-Active Employee ({0}: {1}).").format(
					self.employee, emp_status
				)
			)
		validate_active_appraisal_cycle(self.appraisal_cycle)
		self.validate_duplicate()

		self._sync_reporting_chain()
		self._validate_stage_deadline()
		self._validate_locked_goals_and_ownership()
		self._validate_kpi_rows_basic()
		self._recalculate_pms_scores()

	def before_submit(self):
		if self._is_pms_enabled() and self.custom_pms_stage != "Completed":
			frappe.throw(
				_("PMS Appraisal cannot be submitted until its stage is Completed (currently '{0}').").format(
					self.custom_pms_stage
				),
				title=_("Not Ready for Submit"),
			)

	def _is_pms_enabled(self) -> bool:
		if cint(self.get("custom_pms_enabled")):
			return True
		if self.appraisal_cycle:
			enabled = cint(frappe.db.get_value("Appraisal Cycle", self.appraisal_cycle, "custom_pms_enabled"))
			if enabled:
				self.custom_pms_enabled = 1
				return True
		return False

	def _sync_reporting_chain(self):
		if self.is_new() and self.employee and not self.get("custom_first_reporting"):
			first, second, leadership = get_full_pms_reviewers(self.employee)
			self.custom_first_reporting = first
			self.custom_second_reporting = second
			if not self.get("custom_leadership_approver"):
				self.custom_leadership_approver = leadership

	def _validate_stage_deadline(self):
		if self.flags.get("ignore_pms_deadline_check") or is_hr_admin():
			return
		if is_stage_expired(self):
			frappe.throw(
				_("The submission deadline for stage '{0}' has expired. Please contact HR Admin for an extension.").format(
					self.custom_pms_stage
				),
				frappe.PermissionError,
			)

	def on_update(self):
		# Reset expiry notification flag when HR changes an individual deadline extension
		if not self._is_pms_enabled():
			return
		before = self.get_doc_before_save()
		if not before:
			return
		ext_fields = (
			"custom_ext_goal_setting_deadline",
			"custom_ext_goal_approval_deadline",
			"custom_ext_self_rating_deadline",
			"custom_ext_review_1_deadline",
			"custom_ext_review_2_deadline",
			"custom_ext_final_report_edit_deadline",
		)
		if any(str(before.get(f) or "") != str(self.get(f) or "") for f in ext_fields):
			if self.get("custom_expiry_notified_stage"):
				self.db_set("custom_expiry_notified_stage", "", update_modified=False)

	def _validate_locked_goals_and_ownership(self):
		if self.is_new() or self.flags.get("ignore_pms_field_guards"):
			return

		before = self.get_doc_before_save()
		if not before:
			return

		# Block direct API / Desk form tampering with system-controlled fields (including HR Admin)
		for field in SYSTEM_CONTROLLED_FIELDS:
			if str(before.get(field) or "") != str(self.get(field) or ""):
				frappe.throw(
					_("Field '{0}' is system-controlled and cannot be modified directly.").format(field),
					frappe.PermissionError,
				)

		# HR Admin may still edit individual deadline extensions (custom_ext_*), nothing else on stage/ratings
		if is_hr_admin():
			stage = before.get("custom_pms_stage")
			if stage in ("Final Calibration", "Completed"):
				for f in PROMOTION_MGR_FIELDS + PROMOTION_REV_FIELDS + ("custom_additional_projects",):
					if str(before.get(f) or "") != str(self.get(f) or ""):
						frappe.throw(
							_("HR Admin has view-only access to ratings, promotion decisions, and final scores."),
							frappe.PermissionError,
						)
				before_kpis = before.get("custom_pms_kpis") or []
				after_kpis = self.get("custom_pms_kpis") or []
				if len(before_kpis) != len(after_kpis):
					frappe.throw(_("HR Admin cannot add or remove KPI rows in {0} stage.").format(stage), frappe.PermissionError)
				for b_row, a_row in zip(before_kpis, after_kpis):
					for f in LOCKED_KPI_FIELDS + ("actual_achievement", "employee_justification", "self_rating", "manager_rating", "manager_remarks", "reviewer_rating", "reviewer_remarks"):
						if str(b_row.get(f) or "") != str(a_row.get(f) or ""):
							frappe.throw(
								_("HR Admin has view-only access to KPI ratings and scores in {0} stage.").format(stage),
								frappe.PermissionError,
							)
			return

		stage = before.get("custom_pms_stage")

		# Stage-level header field ownership
		if stage in ("Goal Setting", "Goal Rejected", "Pending Goal Approval", "Self Rating"):
			for f in PROMOTION_MGR_FIELDS + PROMOTION_REV_FIELDS:
				if str(before.get(f) or "") != str(self.get(f) or ""):
					frappe.throw(_("Promotion fields can only be edited during Review 1 / Review 2."), frappe.PermissionError)
		elif stage == "Pending Review 1":
			for f in PROMOTION_REV_FIELDS:
				if str(before.get(f) or "") != str(self.get(f) or ""):
					frappe.throw(_("2nd Reviewer promotion fields cannot be edited during Review 1."), frappe.PermissionError)
			if str(before.get("custom_additional_projects") or "") != str(self.get("custom_additional_projects") or ""):
				frappe.throw(_("Additional Projects cannot be edited during Review 1."), frappe.PermissionError)
		elif stage == "Pending Review 2":
			for f in PROMOTION_MGR_FIELDS:
				if str(before.get(f) or "") != str(self.get(f) or ""):
					frappe.throw(_("1st Reviewer promotion fields cannot be edited during Review 2."), frappe.PermissionError)
			if str(before.get("custom_additional_projects") or "") != str(self.get("custom_additional_projects") or ""):
				frappe.throw(_("Additional Projects cannot be edited during Review 2."), frappe.PermissionError)

		before_kpis = before.get("custom_pms_kpis") or []
		after_kpis = self.get("custom_pms_kpis") or []

		# Once goals are locked, KRA/KPI targets & weightages cannot be altered or rows added/removed
		if cint(before.get("custom_goals_locked")):
			if len(before_kpis) != len(after_kpis):
				frappe.throw(_("Goals are locked after manager approval; KPI rows cannot be added or removed."))

			for b_row, a_row in zip(before_kpis, after_kpis):
				for field in LOCKED_KPI_FIELDS:
					if str(b_row.get(field) or "") != str(a_row.get(field) or ""):
						frappe.throw(
							_("Row {0}: Goals & KPI targets are locked and cannot be modified after manager approval.").format(
								a_row.idx
							)
						)

		# Row-level rating & remarks ownership per stage
		for b_row, a_row in zip(before_kpis, after_kpis):
			if stage in ("Goal Setting", "Goal Rejected", "Pending Goal Approval"):
				for f in ("actual_achievement", "employee_justification", "self_rating", "manager_rating", "manager_remarks", "reviewer_rating", "reviewer_remarks"):
					if str(b_row.get(f) or "") != str(a_row.get(f) or ""):
						frappe.throw(_("Ratings and actuals cannot be entered until goals are approved."))
			elif stage == "Self Rating":
				for f in ("manager_rating", "manager_remarks", "reviewer_rating", "reviewer_remarks"):
					if str(b_row.get(f) or "") != str(a_row.get(f) or ""):
						frappe.throw(_("Employees cannot edit Manager or Reviewer ratings or remarks."))
			elif stage == "Pending Review 1":
				for f in ("actual_achievement", "employee_justification", "self_rating", "reviewer_rating", "reviewer_remarks"):
					if str(b_row.get(f) or "") != str(a_row.get(f) or ""):
						frappe.throw(_("1st Reviewer cannot edit Employee Self-Rating or 2nd Reviewer fields."))
			elif stage == "Pending Review 2":
				for f in ("actual_achievement", "employee_justification", "self_rating", "manager_rating", "manager_remarks"):
					if str(b_row.get(f) or "") != str(a_row.get(f) or ""):
						frappe.throw(_("2nd Reviewer cannot edit Employee Self-Rating or 1st Reviewer fields."))

		# Row-level ownership guard for Learning & Course Recommendations
		before_lr = before.get("custom_learning_requests") or []
		after_lr = self.get("custom_learning_requests") or []
		if stage == "Self Rating":
			for r in after_lr:
				if (r.get("requested_by") or "Employee") != "Employee":
					frappe.throw(_("Employees can only add learning requests with 'Requested By = Employee'."), frappe.PermissionError)
		elif stage == "Pending Review 1":
			before_emp_lr = [
				(r.get("topic_or_course") or "", r.get("where_to_learn") or "", r.get("how_to_learn") or "")
				for r in before_lr
				if (r.get("requested_by") or "Employee") == "Employee"
			]
			after_emp_lr = [
				(r.get("topic_or_course") or "", r.get("where_to_learn") or "", r.get("how_to_learn") or "")
				for r in after_lr
				if (r.get("requested_by") or "Employee") == "Employee"
			]
			if before_emp_lr != after_emp_lr:
				frappe.throw(_("1st Reviewer cannot modify or delete the Employee's learning requests."), frappe.PermissionError)
		else:
			before_sig = [
				(r.get("requested_by") or "", r.get("topic_or_course") or "", r.get("where_to_learn") or "", r.get("how_to_learn") or "")
				for r in before_lr
			]
			after_sig = [
				(r.get("requested_by") or "", r.get("topic_or_course") or "", r.get("where_to_learn") or "", r.get("how_to_learn") or "")
				for r in after_lr
			]
			if before_sig != after_sig:
				frappe.throw(_("Learning requests can only be edited during Self Rating or Review 1."), frappe.PermissionError)

	def _validate_kpi_rows_basic(self):
		total_weightage = 0.0
		for row in self.get("custom_pms_kpis") or []:
			if flt(row.target_kpi) <= 0:
				frappe.throw(_("Row {0}: Target KPI must be a positive number.").format(row.idx))
			if flt(row.weightage) <= 0:
				frappe.throw(_("Row {0}: Weightage (%) must be greater than 0.").format(row.idx))
			if row.actual_achievement is not None and row.actual_achievement != "" and flt(row.actual_achievement) < 0:
				frappe.throw(_("Row {0}: Actual Achievement cannot be negative.").format(row.idx))
			total_weightage += flt(row.weightage)
			row.rating_slabs_info = format_kpi_rating_slabs(row.target_kpi)

		if flt(total_weightage, 2) > 100.0:
			frappe.throw(
				_("Total KPI weightage cannot exceed 100%. Currently it is {0}%.").format(flt(total_weightage, 2)),
				title=_("Invalid Weightage"),
			)

	def _validate_kpi_weightages_exact(self):
		kpis = self.get("custom_pms_kpis") or []
		if not kpis:
			frappe.throw(_("Please add at least one KRA/KPI row before submitting goals."))

		# Perspectives are section titles only; overall sum across all rows must equal 100%
		grand_total = flt(sum(flt(r.weightage) for r in kpis), 2)
		if grand_total != 100.0:
			frappe.throw(
				_("Total weightage across all KRA/KPI rows must be exactly 100% (currently {0}%).").format(
					grand_total
				),
				title=_("Incorrect Weightage Allocation"),
			)

	def _recalculate_pms_scores(self):
		emp_total = 0.0
		mgr_total = 0.0
		rev_total = 0.0
		has_emp = False
		has_mgr = False
		has_rev = False

		for row in self.get("custom_pms_kpis") or []:
			w = flt(row.weightage) / 100.0
			s_val = flt(row.self_rating) if row.self_rating else 0.0
			m_val = flt(row.manager_rating) if row.manager_rating else 0.0
			r_val = flt(row.reviewer_rating) if row.reviewer_rating else 0.0

			if row.self_rating:
				has_emp = True
			if row.manager_rating:
				has_mgr = True
			if row.reviewer_rating:
				has_rev = True

			raw_s = s_val * w
			raw_m = m_val * w
			raw_r = r_val * w

			row.weighted_self_score = flt(raw_s, 2)
			row.weighted_manager_score = flt(raw_m, 2)
			row.weighted_reviewer_score = flt(raw_r, 2)
			row.rating_gap = flt(m_val - s_val, 2) if (row.self_rating and row.manager_rating) else 0.0

			# Sum exact unrounded values to avoid 5.01 rounding overflow
			emp_total += raw_s
			mgr_total += raw_m
			rev_total += raw_r

		self.custom_employee_kra_score = clamp_pms_score(emp_total) if has_emp else 0.0
		self.custom_manager_kra_score = clamp_pms_score(mgr_total) if has_mgr else 0.0
		self.custom_reviewer_kra_score = clamp_pms_score(rev_total) if has_rev else 0.0

		has_final = bool(self.get("custom_final_edited_by"))
		if not has_final:
			if has_rev:
				self.custom_final_kra_score = self.custom_reviewer_kra_score
				has_final = True
			elif has_mgr and not self.get("custom_second_reporting"):
				self.custom_final_kra_score = self.custom_manager_kra_score
				has_final = True

		if has_final:
			self.custom_final_kra_score = clamp_pms_score(self.custom_final_kra_score)
			self.final_score = self.custom_final_kra_score
			self.custom_final_grade = resolve_grade_for_score(self.appraisal_cycle, self.custom_final_kra_score)

	def _assert_actor(self, expected_employee: str | None, role_label: str):
		if is_hr_admin():
			return
		current_emp = get_employee_for_user()
		if not expected_employee or current_emp != expected_employee:
			frappe.throw(
				_("Only the assigned {0} can perform this action.").format(role_label),
				frappe.PermissionError,
			)

	@frappe.whitelist()
	def get_pms_ui_state(self) -> dict:
		"""Return UI permissions and deadline state for the current user."""
		hr_admin = is_hr_admin()
		current_emp = get_employee_for_user()
		stage = self.custom_pms_stage
		expired = is_stage_expired(self)
		deadline = get_effective_stage_deadline(self)

		is_actor = False
		if hr_admin:
			is_actor = True
		elif current_emp:
			if stage in ("Goal Setting", "Goal Rejected", "Self Rating"):
				is_actor = current_emp == self.employee
			elif stage in ("Pending Goal Approval", "Pending Review 1"):
				is_actor = current_emp == self.custom_first_reporting
			elif stage == "Pending Review 2":
				is_actor = current_emp == self.custom_second_reporting
			elif stage == "Final Calibration":
				is_actor = current_emp == self.get("custom_leadership_approver")

		return {
			"is_hr_admin": hr_admin,
			"is_active_actor": is_actor,
			"is_expired": expired,
			"deadline": str(deadline) if deadline else "",
		}

	@frappe.whitelist()
	def submit_goals(self):
		"""Screen 2 -> Screen 3: Employee submits goals to 1st Reviewer."""
		self._assert_actor(self.employee, _("Employee"))
		if self.custom_pms_stage not in ("Goal Setting", "Goal Rejected"):
			frappe.throw(_("Goals can only be submitted in Goal Setting or Goal Rejected stage."))
		if not self.get("custom_first_reporting"):
			frappe.throw(
				_("No 1st Reviewer is assigned for your Appraisal. Please contact HR Admin to assign one in the Appraisal Cycle.")
			)
		self._validate_stage_deadline()
		self._validate_kpi_weightages_exact()

		self.custom_pms_stage = "Pending Goal Approval"
		self.custom_goal_rejection_reason = ""
		self.flags.ignore_pms_field_guards = True
		self.save(ignore_permissions=True)
		send_goals_submitted_email(self)
		return self

	@frappe.whitelist()
	def approve_goals(self):
		"""Screen 3 -> Screen 4: 1st Reviewer approves & locks goals."""
		self._assert_actor(self.custom_first_reporting, _("1st Reviewer"))
		if self.custom_pms_stage != "Pending Goal Approval":
			frappe.throw(_("Goals can only be approved in Pending Goal Approval stage."))
		self._validate_stage_deadline()

		self.custom_goals_locked = 1
		self.custom_pms_stage = "Self Rating"
		self.flags.ignore_pms_field_guards = True
		self.save(ignore_permissions=True)
		send_goals_approved_email(self)
		return self

	@frappe.whitelist()
	def reject_goals(self, reason: str):
		"""Screen 3 -> Screen 2: 1st Reviewer rejects goals with mandatory note."""
		self._assert_actor(self.custom_first_reporting, _("1st Reviewer"))
		if self.custom_pms_stage != "Pending Goal Approval":
			frappe.throw(_("Goals can only be rejected in Pending Goal Approval stage."))
		self._validate_stage_deadline()

		reason = (reason or "").strip()
		if not reason:
			frappe.throw(_("Please provide a rejection note explaining why the goals were rejected."))

		self.custom_goals_locked = 0
		self.custom_goal_rejection_reason = reason
		self.custom_pms_stage = "Goal Rejected"

		# Auto-grant resubmit grace window if Stage 1 deadline already passed
		goal_dl = get_effective_stage_deadline(self, "Goal Setting")
		if goal_dl and goal_dl < getdate(today()):
			approval_dl = get_effective_stage_deadline(self, "Pending Goal Approval")
			grace_dl = getdate(add_days(today(), 3))
			self.custom_ext_goal_setting_deadline = max(approval_dl, grace_dl) if approval_dl else grace_dl

		self.flags.ignore_pms_field_guards = True
		self.save(ignore_permissions=True)
		send_goals_rejected_email(self, reason)
		return self

	@frappe.whitelist()
	def submit_self_rating(self):
		"""Screen 4 -> Screen 5: Employee submits Self-Rating & Learning requests."""
		self._assert_actor(self.employee, _("Employee"))
		if self.custom_pms_stage != "Self Rating":
			frappe.throw(_("Self-Rating can only be submitted in Self Rating stage."))
		self._validate_stage_deadline()

		for row in self.get("custom_pms_kpis") or []:
			if row.actual_achievement is None or row.actual_achievement == "":
				frappe.throw(_("Row {0}: Please enter your Actual Achievement.").format(row.idx))
			if not row.self_rating:
				frappe.throw(_("Row {0}: Please select a Self Rating (1 to 5).").format(row.idx))
			if not (row.employee_justification or "").strip():
				frappe.throw(
					_("Row {0}: Please provide an Explanation & Justification for your Self Rating.").format(row.idx)
				)

		self.custom_pms_stage = "Pending Review 1"
		self.flags.ignore_pms_field_guards = True
		self.save(ignore_permissions=True)
		send_self_rating_submitted_email(self)
		return self

	@frappe.whitelist()
	def submit_review_1(self):
		"""Screen 5 -> Screen 6 (or Final Calibration if no 2nd Reviewer)."""
		self._assert_actor(self.custom_first_reporting, _("1st Reviewer"))
		if self.custom_pms_stage != "Pending Review 1":
			frappe.throw(_("Review 1 can only be submitted in Pending Review 1 stage."))
		self._validate_stage_deadline()

		for row in self.get("custom_pms_kpis") or []:
			if not row.manager_rating:
				frappe.throw(_("Row {0}: Please select a 1st Reporting Rating (1 to 5).").format(row.idx))
			if not (row.manager_remarks or "").strip():
				frappe.throw(_("Row {0}: Please provide 1st Reporting Remarks.").format(row.idx))

		if not self.get("custom_ready_for_promotion"):
			frappe.throw(_("Please select 'Recommend for Promotion? (Yes/No)' before submitting Review 1."))

		if self.custom_ready_for_promotion == "Yes":
			if not self.get("custom_requested_promotion_role"):
				frappe.throw(_("Please select the Requested Promotion Role (Designation)."))
			if not (self.get("custom_promotion_reasons") or "").strip():
				frappe.throw(_("Please provide Promotion Reasons."))

		if self.get("custom_second_reporting"):
			self.custom_pms_stage = "Pending Review 2"
			self.flags.ignore_pms_field_guards = True
			self.save(ignore_permissions=True)
			send_review_1_submitted_email(self)
		else:
			# No 2nd Reviewer — 1st Reviewer's rating becomes Final Rating
			if self.custom_ready_for_promotion == "Yes":
				self.custom_reviewer_promotion_approval = "Approved"
				self.custom_reviewer_promotion_remarks = _("Auto-approved (no 2nd Reviewer assigned)")
			self.custom_pms_stage = "Final Calibration"
			self.flags.ignore_pms_field_guards = True
			self.save(ignore_permissions=True)
			send_calibration_ready_email(self)
		return self

	@frappe.whitelist()
	def submit_review_2(self):
		"""Screen 6 -> Screen 7: 2nd Reviewer submits final rating & promotion decision."""
		self._assert_actor(self.custom_second_reporting, _("2nd Reviewer"))
		if self.custom_pms_stage != "Pending Review 2":
			frappe.throw(_("Review 2 can only be submitted in Pending Review 2 stage."))
		self._validate_stage_deadline()

		for row in self.get("custom_pms_kpis") or []:
			if not row.reviewer_rating:
				frappe.throw(_("Row {0}: Please select a 2nd Reporting Rating (1 to 5).").format(row.idx))
			if not (row.reviewer_remarks or "").strip():
				frappe.throw(_("Row {0}: Please provide 2nd Reporting Remarks.").format(row.idx))

		if self.get("custom_ready_for_promotion") == "Yes" and not self.get("custom_reviewer_promotion_approval"):
			frappe.throw(_("Please Approve or Reject the Promotion recommendation before submitting Review 2."))

		self.custom_pms_stage = "Final Calibration"
		self.flags.ignore_pms_field_guards = True
		self.save(ignore_permissions=True)
		send_calibration_ready_email(self)
		return self

	@frappe.whitelist()
	def send_back_to_manager(self, reason: str):
		"""Screen 6 -> Screen 5: 2nd Reviewer returns review to 1st Reviewer."""
		self._assert_actor(self.custom_second_reporting, _("2nd Reviewer"))
		if self.custom_pms_stage != "Pending Review 2":
			frappe.throw(_("Can only send back to 1st Reviewer from Pending Review 2 stage."))
		self._validate_stage_deadline()

		reason = (reason or "").strip()
		if not reason:
			frappe.throw(_("Please provide a remark explaining why the form is being sent back."))

		# Clear stale 2nd reviewer ratings, remarks, promotion decision & derived final scores
		for row in self.get("custom_pms_kpis") or []:
			row.reviewer_rating = ""
			row.reviewer_remarks = ""
			row.weighted_reviewer_score = 0.0
		self.custom_reviewer_promotion_approval = ""
		self.custom_reviewer_promotion_remarks = ""
		self.custom_reviewer_kra_score = 0.0
		self.custom_final_kra_score = 0.0
		self.final_score = 0.0
		self.custom_final_grade = ""

		self.custom_goal_rejection_reason = reason
		self.custom_pms_stage = "Pending Review 1"

		# Auto-grant revision grace window if Stage 4 deadline already passed
		rev1_dl = get_effective_stage_deadline(self, "Pending Review 1")
		if rev1_dl and rev1_dl < getdate(today()):
			rev2_dl = get_effective_stage_deadline(self, "Pending Review 2")
			grace_dl = getdate(add_days(today(), 3))
			self.custom_ext_review_1_deadline = max(rev2_dl, grace_dl) if rev2_dl else grace_dl

		self.flags.ignore_pms_field_guards = True
		self.save(ignore_permissions=True)
		send_review_2_sent_back_email(self, reason)
		return self
