import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, today

from hrms.hr.doctype.appraisal_cycle.appraisal_cycle import AppraisalCycle

from hrms_custom.hrms_custom.utils.pms_notifications import (
	send_cycle_launch_email,
	send_final_result_email,
)
from hrms_custom.hrms_custom.utils.pms_utils import (
	DEFAULT_GRADE_SCALE,
	STAGE_DEADLINE_MAP,
	get_full_pms_reviewers,
	is_hr_admin,
	resolve_grade_for_score,
)


def _get_indian_fy_range(period_str: str | None) -> tuple[str, str] | None:
	if not period_str:
		return None
	code = period_str.strip().split(" ")[0].upper()
	now = getdate(today())
	fy = now.year - 1 if now.month < 4 else now.year
	ranges = {
		"Q1": (f"{fy}-04-01", f"{fy}-06-30"),
		"Q2": (f"{fy}-07-01", f"{fy}-09-30"),
		"Q3": (f"{fy}-10-01", f"{fy}-12-31"),
		"Q4": (f"{fy + 1}-01-01", f"{fy + 1}-03-31"),
		"H1": (f"{fy}-04-01", f"{fy}-09-30"),
		"H2": (f"{fy}-10-01", f"{fy + 1}-03-31"),
		"FY": (f"{fy}-04-01", f"{fy + 1}-03-31"),
	}
	return ranges.get(code)


class CustomAppraisalCycle(AppraisalCycle):
	def validate(self):
		if cint(self.get("custom_pms_enabled")) and self.get("custom_cycle_period"):
			fy_range = _get_indian_fy_range(self.get("custom_cycle_period"))
			if fy_range:
				if not self.get("start_date"):
					self.start_date = fy_range[0]
				if not self.get("end_date"):
					self.end_date = fy_range[1]
		super().validate()
		if cint(self.get("custom_pms_enabled")):
			self._populate_default_grade_scale()
			self._validate_pms_deadlines()
			self._validate_pms_grade_scale()
			self._validate_appraisee_reviewers()

	def on_update(self):
		if cint(self.get("custom_pms_enabled")):
			self._sync_reviewers_to_open_appraisals()
			self._handle_deadline_extensions_and_grade_refresh()

	def _validate_appraisee_reviewers(self):
		for row in self.get("appraisees") or []:
			emp = row.get("employee")
			r1 = row.get("custom_first_reporting")
			r2 = row.get("custom_second_reporting")
			if emp and r1 and r1 == emp:
				frappe.throw(
					_("Row {0} ({1}): Employee cannot be their own Appraiser.").format(row.idx, emp),
					title=_("Invalid Appraiser Assignment"),
				)
			if emp and r2 and r2 == emp:
				frappe.throw(
					_("Row {0} ({1}): Employee cannot be their own Reviewer.").format(row.idx, emp),
					title=_("Invalid Reviewer Assignment"),
				)
			if r1 and r2 and r1 == r2:
				frappe.throw(
					_("Row {0} ({1}): Appraiser and Reviewer cannot be the same employee ({2}).").format(
						row.idx, emp, r1
					),
					title=_("Duplicate Appraiser/Reviewer Assignment"),
				)

	def _handle_deadline_extensions_and_grade_refresh(self):
		before = self.get_doc_before_save()
		if not before:
			return

		# Reset expiry notification flag for any stage whose global deadline was extended
		for stage_name, (_, cycle_field) in STAGE_DEADLINE_MAP.items():
			old_dt = before.get(cycle_field)
			new_dt = self.get(cycle_field)
			if old_dt and new_dt and getdate(new_dt) > getdate(old_dt):
				frappe.db.sql(
					"""
					UPDATE `tabAppraisal`
					SET custom_expiry_notified_stage = ''
					WHERE appraisal_cycle = %s
					  AND custom_pms_stage = %s
					  AND custom_expiry_notified_stage = %s
					  AND docstatus != 2
					""",
					(self.name, stage_name, stage_name),
				)

		# Refresh grades on Final Calibration appraisals if the cycle's grade scale changed
		old_scale = [
			(r.get("grade"), flt(r.get("min_score"), 2), flt(r.get("max_score"), 2))
			for r in (before.get("custom_grade_scale") or [])
		]
		new_scale = [
			(r.get("grade"), flt(r.get("min_score"), 2), flt(r.get("max_score"), 2))
			for r in (self.get("custom_grade_scale") or [])
		]
		if old_scale != new_scale:
			cal_rows = frappe.get_all(
				"Appraisal",
				filters={"appraisal_cycle": self.name, "custom_pms_stage": "Final Calibration", "docstatus": ["!=", 2]},
				fields=["name", "custom_final_kra_score", "custom_final_grade"],
			)
			for apr in cal_rows:
				new_grade = resolve_grade_for_score(self.name, apr.custom_final_kra_score)
				if new_grade != apr.custom_final_grade:
					frappe.db.set_value("Appraisal", apr.name, "custom_final_grade", new_grade, update_modified=False)

	def _populate_default_grade_scale(self):
		if not self.get("custom_grade_scale"):
			for row in DEFAULT_GRADE_SCALE:
				self.append("custom_grade_scale", row)

	def _validate_pms_deadlines(self):
		ordered_fields = [
			("custom_goal_setting_deadline", _("1. Employee Goal Setting Deadline")),
			("custom_goal_approval_deadline", _("2. Goal Approval (Appraiser) Deadline")),
			("custom_self_rating_deadline", _("3. Employee Self-Rating Deadline")),
			("custom_review_1_deadline", _("4. Appraiser Review Deadline")),
			("custom_review_2_deadline", _("5. Reviewer Review Deadline")),
			("custom_final_report_edit_deadline", _("6. Final Report Editing Deadline")),
			("custom_final_results_email_date", _("7. Final Results Email Date")),
		]

		prev_date = None
		prev_label = None
		for fieldname, label in ordered_fields:
			val = self.get(fieldname)
			if not val:
				continue
			cur_date = getdate(val)
			if prev_date and cur_date < prev_date:
				frappe.throw(
					_("{0} ({1}) cannot be earlier than {2} ({3}).").format(
						label, cur_date, prev_label, prev_date
					),
					title=_("Invalid Stage Deadline Order"),
				)
			prev_date = cur_date
			prev_label = label

	def _validate_pms_grade_scale(self):
		rows = sorted(self.get("custom_grade_scale") or [], key=lambda r: flt(r.min_score))
		if not rows:
			return

		prev_max = None
		for row in rows:
			if flt(row.min_score) < 0 or flt(row.max_score) > 5:
				frappe.throw(
					_("Grade {0}: Min/Max score must be between 0 and 5.").format(row.grade),
					title=_("Invalid Grade Scale"),
				)
			if flt(row.min_score) > flt(row.max_score):
				frappe.throw(
					_("Grade {0}: Min Score ({1}) cannot exceed Max Score ({2}).").format(
						row.grade, row.min_score, row.max_score
					),
					title=_("Invalid Grade Scale"),
				)
			if prev_max is not None and flt(row.min_score) <= prev_max:
				frappe.throw(
					_("Grade {0} overlaps with the previous grade band.").format(row.grade),
					title=_("Overlapping Grade Scale"),
				)
			if prev_max is not None and flt(row.min_score - prev_max, 2) > 0.02:
				frappe.msgprint(
					_("Note: There is a gap between {0} and {1} before Grade {2}.").format(
						prev_max, row.min_score, row.grade
					),
					indicator="orange",
					alert=True,
				)
			prev_max = flt(row.max_score)

		if flt(rows[0].min_score, 2) > 0.0 or flt(rows[-1].max_score, 2) < 5.0:
			frappe.msgprint(
				_("Note: Grade Scale should cover 0.00 to 5.00 completely (currently {0} to {1}).").format(
					rows[0].min_score, rows[-1].max_score
				),
				indicator="orange",
				alert=True,
			)

	def get_employees_for_appraisal(self):
		if not cint(self.get("custom_pms_enabled")):
			return super().get_employees_for_appraisal()

		# Custom PMS creates appraisals strictly based on Company (all Active employees)
		return frappe.db.get_all(
			"Employee",
			filters={"status": "Active", "company": self.company},
			fields=["name", "employee_name", "branch", "designation", "department"],
		)

	@frappe.whitelist()
	def set_employees(self):
		"""Populate appraisees with Company Active employees while preserving existing HR Appraiser/Reviewer overrides."""
		if not cint(self.get("custom_pms_enabled")):
			return super().set_employees()

		self.check_permission("write")
		employees = self.get_employees_for_appraisal()

		if not employees:
			self.set("appraisees", [])
			frappe.msgprint(_("No Active employees found for Company {0}.").format(self.company))
			return self

		existing_overrides = {
			row.employee: {
				"custom_first_reporting": row.get("custom_first_reporting"),
				"custom_second_reporting": row.get("custom_second_reporting"),
				"custom_leadership_approver": row.get("custom_leadership_approver"),
			}
			for row in (self.get("appraisees") or [])
			if row.get("employee")
		}

		self.set("appraisees", [])
		for data in employees:
			if data.name in existing_overrides:
				ov = existing_overrides[data.name]
				first_rep = ov.get("custom_first_reporting")
				second_rep = ov.get("custom_second_reporting")
				leadership = ov.get("custom_leadership_approver")
			else:
				first_rep, second_rep, leadership = get_full_pms_reviewers(data.name)
			self.append(
				"appraisees",
				{
					"employee": data.name,
					"employee_name": data.employee_name,
					"branch": data.branch,
					"designation": data.designation,
					"department": data.department,
					"custom_first_reporting": first_rep,
					"custom_second_reporting": second_rep,
					"custom_leadership_approver": leadership,
				},
			)

		return self

	def _sync_reviewers_to_open_appraisals(self):
		"""Sync any HR overrides on Appraisees table to open (non-Completed) Appraisals without altering Employee master."""
		for row in self.get("appraisees") or []:
			apr_info = frappe.db.get_value(
				"Appraisal",
				{"employee": row.employee, "appraisal_cycle": self.name, "docstatus": ["!=", 2]},
				[
					"name",
					"custom_pms_stage",
					"custom_first_reporting",
					"custom_second_reporting",
					"custom_leadership_approver",
				],
				as_dict=True,
			)
			if not apr_info or apr_info.custom_pms_stage == "Completed":
				continue

			changes = {}
			notes = []
			for field, label in (
				("custom_first_reporting", _("Appraiser")),
				("custom_second_reporting", _("Reviewer")),
				("custom_leadership_approver", _("Leadership (Final Report Editor)")),
			):
				new_val = row.get(field) or None
				old_val = apr_info.get(field) or None
				if new_val != old_val:
					if (
						field == "custom_first_reporting"
						and not new_val
						and apr_info.custom_pms_stage in ("Pending Goal Approval", "Pending Review 1")
					):
						frappe.throw(
							_("Cannot clear Appraiser for {0} while Appraisal {1} is in '{2}' stage.").format(
								row.employee, apr_info.name, apr_info.custom_pms_stage
							)
						)
					if (
						field == "custom_second_reporting"
						and not new_val
						and apr_info.custom_pms_stage == "Pending Review 2"
					):
						frappe.throw(
							_("Cannot clear Reviewer for {0} while Appraisal {1} is in 'Reviewer Review' stage.").format(
								row.employee, apr_info.name
							)
						)
					changes[field] = new_val
					notes.append(f"{label}: {old_val or 'None'} -> {new_val or 'None'}")

			if changes:
				frappe.db.set_value("Appraisal", apr_info.name, changes, update_modified=True)
				frappe.get_doc("Appraisal", apr_info.name).add_comment(
					"Comment",
					_("Reviewer/Leadership updated from Appraisal Cycle {0} by {1}:<br>{2}").format(
						self.name, frappe.session.user, "<br>".join(notes)
					),
				)

	@frappe.whitelist()
	def create_appraisals(self):
		if not cint(self.get("custom_pms_enabled")):
			return super().create_appraisals()

		self.check_permission("write")
		if not self.appraisees:
			self.set_employees()
			if not self.appraisees:
				frappe.throw(
					_("No Active employees found for Company {0}.").format(self.company),
					title=_("No Employees Found"),
				)
			self.save()

		if len(self.appraisees) > 30:
			frappe.enqueue(
				create_pms_appraisals_for_cycle,
				queue="long",
				timeout=600,
				appraisal_cycle_name=self.name,
			)
			frappe.msgprint(
				_("PMS Appraisal creation & launch emails are queued."),
				alert=True,
				indicator="blue",
			)
		else:
			created, skipped, email_failed = create_pms_appraisals_for_cycle(self.name, publish_progress=True)
			if self.status == "Not Started":
				self.db_set("status", "In Progress")
			self.reload()
			msg = _("Created {0} PMS Appraisal(s).").format(created)
			if created and email_failed == 0:
				msg += " " + _("Launch emails queued.")
			elif email_failed:
				msg += " " + _("{0} launch email(s) failed to queue — check Email Account / Error Log.").format(email_failed)
			if skipped:
				msg += " " + _("{0} skipped (already exist or overlapping period).").format(skipped)
			frappe.msgprint(msg, alert=True, indicator="orange" if email_failed else "green")

	@frappe.whitelist()
	def complete_cycle(self):
		if not cint(self.get("custom_pms_enabled")):
			return super().complete_cycle()

		self.check_permission("write")
		pending = frappe.db.count(
			"Appraisal",
			{
				"appraisal_cycle": self.name,
				"docstatus": ["!=", 2],
				"custom_pms_stage": ["!=", "Completed"],
			},
		)
		if pending:
			frappe.throw(
				_("{0} Appraisal(s) are not in 'Completed' stage yet. Complete or cancel them first.").format(
					frappe.bold(pending)
				),
				title=_("Pending Appraisals"),
			)

		self.status = "Completed"
		self.save()

	@frappe.whitelist()
	def get_pms_cycle_summary(self) -> dict:
		frappe.has_permission("Appraisal Cycle", "read", self.name, throw=True)
		rows = frappe.get_all(
			"Appraisal",
			filters={"appraisal_cycle": self.name, "docstatus": ["!=", 2]},
			fields=["custom_pms_stage"],
		)
		summary = {
			"total": len(rows),
			"goal_setting": 0,
			"pending_approval": 0,
			"self_rating": 0,
			"pending_reviews": 0,
			"final_calibration": 0,
			"completed": 0,
		}
		for r in rows:
			st = r.custom_pms_stage
			if st in ("Goal Setting", "Goal Rejected"):
				summary["goal_setting"] += 1
			elif st == "Pending Goal Approval":
				summary["pending_approval"] += 1
			elif st == "Self Rating":
				summary["self_rating"] += 1
			elif st in ("Pending Review 1", "Pending Review 2"):
				summary["pending_reviews"] += 1
			elif st == "Final Calibration":
				summary["final_calibration"] += 1
			elif st == "Completed":
				summary["completed"] += 1
		return summary

	@frappe.whitelist()
	def send_final_results_now(self):
		"""HR Admin manual trigger to email Screen 8 Final Performance Results."""
		if not is_hr_admin():
			frappe.throw(_("Only HR Admin can dispatch Final Performance Results."), frappe.PermissionError)

		appraisals = frappe.get_all(
			"Appraisal",
			filters={
				"appraisal_cycle": self.name,
				"docstatus": ["!=", 2],
				"custom_pms_stage": ["in", ["Final Calibration", "Completed"]],
				"custom_result_email_sent": 0,
			},
			pluck="name",
		)

		sent_count = 0
		for name in appraisals:
			doc = frappe.get_doc("Appraisal", name)
			if send_final_result_email(doc):
				doc.db_set("custom_pms_stage", "Completed", update_modified=False)
				doc.db_set("custom_result_email_sent", 1, update_modified=False)
				sent_count += 1

		remaining = frappe.db.count(
			"Appraisal",
			{
				"appraisal_cycle": self.name,
				"docstatus": ["!=", 2],
				"custom_result_email_sent": 0,
			},
		)
		if remaining == 0 and sent_count > 0:
			self.db_set("custom_results_dispatched", 1, update_modified=False)

		return {"sent_count": sent_count}


def create_pms_appraisals_for_cycle(appraisal_cycle_name: str, publish_progress: bool = False) -> tuple[int, int, int]:
	cycle = frappe.get_doc("Appraisal Cycle", appraisal_cycle_name)
	created = 0
	skipped = 0
	email_failed = 0
	total = len(cycle.appraisees)

	for idx, row in enumerate(cycle.appraisees, start=1):
		if frappe.db.exists(
			"Appraisal",
			{"employee": row.employee, "appraisal_cycle": cycle.name, "docstatus": ["!=", 2]},
		):
			skipped += 1
			continue

		if row.get("custom_first_reporting") or row.get("custom_second_reporting") or row.get("custom_leadership_approver"):
			first_rep = row.get("custom_first_reporting")
			second_rep = row.get("custom_second_reporting")
			leadership = row.get("custom_leadership_approver")
		else:
			first_rep, second_rep, leadership = get_full_pms_reviewers(row.employee)

		appraisal = frappe.get_doc(
			{
				"doctype": "Appraisal",
				"company": cycle.company,
				"employee": row.employee,
				"appraisal_cycle": cycle.name,
				"start_date": cycle.start_date,
				"end_date": cycle.end_date,
				"custom_pms_enabled": 1,
				"custom_pms_stage": "Goal Setting",
				"custom_first_reporting": first_rep,
				"custom_second_reporting": second_rep,
				"custom_leadership_approver": leadership,
				"custom_goals_locked": 0,
			}
		)

		# Auto-import any valid saved PMS Goal Draft rows for this employee
		draft_doc = None
		imported_from_draft = False
		draft_skip_note = None
		if frappe.db.exists("PMS Goal Draft", row.employee):
			draft_doc = frappe.get_doc("PMS Goal Draft", row.employee)
			draft_kpis = draft_doc.get("custom_pms_kpis") or []
			if draft_doc.status == "Draft" and draft_kpis:
				valid_draft = all(flt(k.target_kpi) > 0 and flt(k.weightage) > 0 for k in draft_kpis)
				total_wt = flt(sum(flt(k.weightage) for k in draft_kpis), 2)
				if valid_draft and total_wt <= 100.0:
					for kpi in draft_kpis:
						appraisal.append(
							"custom_pms_kpis",
							{
								"perspective": kpi.perspective,
								"kra": kpi.kra,
								"kpi_description": kpi.kpi_description,
								"target_kpi": kpi.target_kpi,
								"weightage": kpi.weightage,
							},
						)
					imported_from_draft = True
				else:
					frappe.log_error(
						f"Skipped invalid PMS Goal Draft for {row.employee} (total_wt={total_wt}%)",
						"PMS Goal Draft Import Skipped",
					)
					draft_skip_note = _(
						"Saved PMS Goal Draft could not be auto-imported (total weightage {0}% or invalid KPI target). Please enter goals manually."
					).format(total_wt)

		try:
			appraisal.flags.ignore_pms_deadline_check = True
			appraisal.insert(ignore_permissions=True)
		except frappe.DuplicateEntryError:
			skipped += 1
			continue
		except frappe.ValidationError as exc:
			if imported_from_draft:
				frappe.log_error(frappe.get_traceback(), f"PMS Goal Draft Fallback ({row.employee})")
				appraisal.set("custom_pms_kpis", [])
				imported_from_draft = False
				try:
					appraisal.insert(ignore_permissions=True)
				except frappe.ValidationError:
					skipped += 1
					continue
			else:
				err_msg = str(exc).lower()
				if "already" in err_msg or "overlap" in err_msg or "duplicate" in err_msg:
					frappe.log_error(frappe.get_traceback(), f"PMS Appraisal Skipped ({row.employee})")
					skipped += 1
					continue
				raise

		if draft_skip_note:
			appraisal.add_comment("Comment", draft_skip_note)

		if imported_from_draft and draft_doc:
			draft_doc.set("custom_pms_kpis", [])
			draft_doc.status = "Imported"
			draft_doc.last_imported_cycle = cycle.name
			draft_doc.save(ignore_permissions=True)

		if not send_cycle_launch_email(appraisal, cycle):
			email_failed += 1
		created += 1

		if publish_progress and total:
			frappe.publish_progress(
				idx * 100 / total,
				title=_("Creating PMS Appraisals") + "...",
			)

	if cycle.status == "Not Started":
		cycle.db_set("status", "In Progress")

	return created, skipped, email_failed
