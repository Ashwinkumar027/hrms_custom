import unittest

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from hrms_custom.hrms_custom.report.final_kra_report.final_kra_report import (
	edit_final_rating,
	get_data as get_final_kra_report_data,
)
from hrms_custom.hrms_custom.utils.pms_utils import (
	clamp_pms_score,
	format_kpi_rating_slabs,
	resolve_grade_for_score,
	suggest_rating_from_actual,
)


def _ensure_user(email: str, first_name: str, roles: list[str]) -> str:
	if not frappe.db.exists("User", email):
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": first_name,
				"enabled": 1,
				"send_welcome_email": 0,
				"roles": [{"role": r} for r in roles],
			}
		)
		user.insert(ignore_permissions=True)
	else:
		user = frappe.get_doc("User", email)
		existing = {r.role for r in user.roles}
		changed = False
		for r in roles:
			if r not in existing:
				user.append("roles", {"role": r})
				changed = True
		if changed:
			user.save(ignore_permissions=True)
	return email


def _ensure_employee(emp_id: str, name: str, company: str, user_id: str, reports_to: str | None = None) -> str:
	existing = frappe.db.get_value("Employee", {"user_id": user_id}, "name")
	if existing:
		if reports_to is not None and frappe.db.get_value("Employee", existing, "reports_to") != reports_to:
			frappe.db.set_value("Employee", existing, "reports_to", reports_to)
		frappe.db.set_value("Employee", existing, "status", "Active")
		return existing

	emp = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": name,
			"employee_number": f"{emp_id}-{frappe.generate_hash(length=4)}",
			"custom_roles_responsibilities": "PMS Test Role",
			"ctc": 500000,
			"gender": "Prefer not to say",
			"date_of_birth": "1995-01-01",
			"date_of_joining": "2023-01-01",
			"status": "Active",
			"company": company,
			"user_id": user_id,
			"company_email": user_id,
			"reports_to": reports_to,
		}
	)
	emp.insert(ignore_permissions=True)
	return emp.name


class TestPMSWorkflow(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value(
			"Company", {}, "name"
		)
		cls.hr_user = _ensure_user("pms_hr@example.com", "PMS HR", ["Employee", "HR Manager"])
		cls.top_user = _ensure_user("pms_top@example.com", "PMS Top", ["Employee", "PMS Final Approver"])
		cls.rev_user = _ensure_user("pms_rev@example.com", "PMS Rev", ["Employee"])
		cls.mgr_user = _ensure_user("pms_mgr@example.com", "PMS Mgr", ["Employee"])
		cls.emp_user = _ensure_user("pms_emp@example.com", "PMS Emp", ["Employee"])
		cls.outsider_user = _ensure_user("pms_out@example.com", "PMS Out", ["Employee", "PMS Final Approver"])

		cls.hr_emp = _ensure_employee("PMS-HR", "PMS HR", cls.company, cls.hr_user, None)
		cls.top_emp = _ensure_employee("PMS-TOP", "PMS Top", cls.company, cls.top_user, None)
		cls.rev_emp = _ensure_employee("PMS-REV", "PMS Rev", cls.company, cls.rev_user, cls.top_emp)
		cls.mgr_emp = _ensure_employee("PMS-MGR", "PMS Mgr", cls.company, cls.mgr_user, cls.rev_emp)
		cls.emp = _ensure_employee("PMS-EMP", "PMS Emp", cls.company, cls.emp_user, cls.mgr_emp)
		cls.outsider_emp = _ensure_employee("PMS-OUT", "PMS Out", cls.company, cls.outsider_user, None)

		from frappe.utils.nestedset import rebuild_tree

		rebuild_tree("Employee")

		if not frappe.db.exists("Designation", "Senior Analyst"):
			frappe.get_doc({"doctype": "Designation", "designation_name": "Senior Analyst"}).insert(
				ignore_permissions=True
			)

	def _create_cycle(self, suffix: str, goal_deadline_offset: int = 10, start_offset: int = -10):
		name = f"PMS Test Cycle {suffix} {frappe.generate_hash(length=5)}"
		base = today()
		cycle = frappe.get_doc(
			{
				"doctype": "Appraisal Cycle",
				"cycle_name": name,
				"company": self.company,
				"start_date": add_days(base, start_offset),
				"end_date": add_days(base, start_offset + 90),
				"custom_pms_enabled": 1,
				"custom_cycle_frequency": "Quarterly (4/Year)",
				"custom_cycle_period": "Q1 (Apr - Jun)",
				"custom_goal_setting_deadline": add_days(base, goal_deadline_offset),
				"custom_goal_approval_deadline": add_days(base, goal_deadline_offset + 5),
				"custom_self_rating_deadline": add_days(base, goal_deadline_offset + 10),
				"custom_review_1_deadline": add_days(base, goal_deadline_offset + 15),
				"custom_review_2_deadline": add_days(base, goal_deadline_offset + 20),
				"custom_final_report_edit_deadline": add_days(base, goal_deadline_offset + 25),
				"custom_final_results_email_date": add_days(base, goal_deadline_offset + 30),
				"appraisees": [
					{
						"employee": self.emp,
						"custom_first_reporting": self.mgr_emp,
						"custom_second_reporting": self.rev_emp,
						"custom_leadership_approver": self.top_emp,
					}
				],
			}
		)
		cycle.insert(ignore_permissions=True)
		return cycle

	def _add_valid_kpis(self, appraisal):
		# Non-70/30 per-row weightages with omitted perspective (Process omitted) -> total = 100%
		appraisal.set(
			"custom_pms_kpis",
			[
				{
					"perspective": "Financial",
					"kra": "Revenue Growth",
					"kpi_description": "Bonds Sales (Lakhs)",
					"target_kpi": 200,
					"weightage": 50,
				},
				{
					"perspective": "Customer",
					"kra": "Client Satisfaction",
					"kpi_description": "Clients Met",
					"target_kpi": 100,
					"weightage": 30,
				},
				{
					"perspective": "Team and Growth",
					"kra": "Skill Building",
					"kpi_description": "Trainings Completed",
					"target_kpi": 5,
					"weightage": 20,
				},
			],
		)

	def test_01_slab_grade_and_rounding_helpers(self):
		slabs = format_kpi_rating_slabs(100)
		self.assertIn("0–20", slabs)
		self.assertIn(">80–100+", slabs)
		self.assertEqual(suggest_rating_from_actual(100, 15), "1")
		self.assertEqual(suggest_rating_from_actual(100, 35), "2")
		self.assertEqual(suggest_rating_from_actual(100, 55), "3")
		self.assertEqual(suggest_rating_from_actual(100, 75), "4")
		self.assertEqual(suggest_rating_from_actual(100, 95), "5")

		# Unrounded sum 33.33% + 33.33% + 33.34% at rating 5 must clamp cleanly to 5.00
		raw_sum = 5 * 0.3333 + 5 * 0.3333 + 5 * 0.3334
		self.assertEqual(clamp_pms_score(raw_sum), 5.0)
		self.assertEqual(clamp_pms_score(5.01), 5.0)
		self.assertEqual(resolve_grade_for_score("NON_EXISTENT", 0.0), "E")

	def test_02_full_8_stage_lifecycle_overrides_and_goal_draft(self):
		frappe.set_user("Administrator")
		cycle = self._create_cycle("FullFlow")

		# Verify Company-based set_employees() populates 1st, 2nd & Leadership
		cycle.set_employees()
		emp_row = next((r for r in cycle.appraisees if r.employee == self.emp), None)
		self.assertIsNotNone(emp_row)
		self.assertEqual(emp_row.custom_first_reporting, self.mgr_emp)
		self.assertEqual(emp_row.custom_second_reporting, self.rev_emp)
		self.assertEqual(emp_row.custom_leadership_approver, self.top_emp)

		# Keep only our test employee row for focused execution
		cycle.set("appraisees", [emp_row])
		cycle.save()
		cycle.create_appraisals()

		apr_name = frappe.db.get_value(
			"Appraisal", {"appraisal_cycle": cycle.name, "employee": self.emp}, "name"
		)
		self.assertTrue(apr_name, msg=f"message_log={frappe.message_log}, appraisees={len(cycle.appraisees)}")
		self.assertTrue(apr_name)

		# Screen 2: Employee submits invalid weightage (60%) -> fails; non-70/30 (50/30/20=100%) -> passes
		frappe.set_user(self.emp_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		apr.append(
			"custom_pms_kpis",
			{
				"perspective": "Financial",
				"kra": "Sales",
				"kpi_description": "Revenue",
				"target_kpi": 100,
				"weightage": 60,
			},
		)
		apr.save()
		with self.assertRaises(frappe.ValidationError):
			apr.submit_goals()

		# Direct API tampering of custom_pms_stage must fail
		apr.custom_pms_stage = "Completed"
		with self.assertRaises(frappe.PermissionError):
			apr.save()

		apr.reload()
		self._add_valid_kpis(apr)
		apr.save()
		apr.submit_goals()
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Pending Goal Approval")

		# Screen 3: 1st Reviewer rejects without reason -> fails; with reason -> succeeds
		frappe.set_user(self.mgr_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		with self.assertRaises(frappe.ValidationError):
			apr.reject_goals("")
		apr.reject_goals("Increase customer KPI target")
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Goal Rejected")

		# Employee resubmits
		frappe.set_user(self.emp_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		apr.submit_goals()

		# 1st Reviewer approves -> locks goals
		frappe.set_user(self.mgr_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		apr.approve_goals()
		apr.reload()
		self.assertEqual(apr.custom_goals_locked, 1)
		self.assertEqual(apr.custom_pms_stage, "Self Rating")

		# Screen 4: Locked target mutation by Employee must fail
		frappe.set_user(self.emp_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		apr.custom_pms_kpis[0].target_kpi = 999
		with self.assertRaises(frappe.ValidationError):
			apr.save()

		# Reload & verify Explanation & Justification is mandatory on every KPI row
		apr = frappe.get_doc("Appraisal", apr_name)
		for row in apr.custom_pms_kpis:
			row.actual_achievement = row.target_kpi
			row.self_rating = "4"
			row.employee_justification = ""
		apr.save()
		with self.assertRaises(frappe.ValidationError):
			apr.submit_self_rating()

		for row in apr.custom_pms_kpis:
			row.employee_justification = "Achieved target"
		apr.append(
			"custom_learning_requests",
			{
				"requested_by": "Employee",
				"topic_or_course": "NISM Series V-A",
				"where_to_learn": "Aionion LMS",
				"how_to_learn": "Self-paced module",
			},
		)
		apr.save()
		apr.submit_self_rating()
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Pending Review 1")
		self.assertEqual(apr.custom_employee_kra_score, 4.0)

		# Screen 5: 1st Reviewer review + Recommend for Promotion = Yes
		frappe.set_user(self.mgr_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		for row in apr.custom_pms_kpis:
			row.manager_rating = "5"
			row.manager_remarks = "Strong delivery"
		apr.custom_ready_for_promotion = "Yes"
		apr.custom_requested_promotion_role = "Senior Analyst"
		apr.custom_promotion_reasons = "Consistent top performer"
		apr.save()
		apr.submit_review_1()
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Pending Review 2")
		self.assertEqual(apr.custom_manager_kra_score, 5.0)
		self.assertEqual(apr.custom_pms_kpis[0].rating_gap, 1.0)

		# Screen 6: 2nd Reviewer sends back -> clears stale reviewer/final scores
		frappe.set_user(self.rev_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		apr.custom_pms_kpis[0].reviewer_rating = "4"
		apr.save()
		apr.send_back_to_manager("Re-check customer metric")
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Pending Review 1")
		self.assertEqual(apr.custom_reviewer_kra_score, 0.0)
		self.assertEqual(apr.custom_final_kra_score, 0.0)

		# 1st Reviewer resubmits, 2nd Reviewer finalizes
		frappe.set_user(self.mgr_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		apr.submit_review_1()

		frappe.set_user(self.rev_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		for row in apr.custom_pms_kpis:
			row.reviewer_rating = "4"
			row.reviewer_remarks = "Agreed with slight calibration"
		apr.custom_reviewer_promotion_approval = "Approved"
		apr.save()
		apr.submit_review_2()
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Final Calibration")
		self.assertEqual(apr.custom_final_kra_score, 4.0)
		self.assertEqual(apr.custom_final_grade, "B")

		# Screen 7: HR Manager is strictly View-Only; Outsider blocked; Assigned Leadership edits
		frappe.set_user(self.hr_user)
		hr_rows = get_final_kra_report_data(frappe._dict({"appraisal_cycle": cycle.name}))
		self.assertEqual(len(hr_rows), 1)
		with self.assertRaises(frappe.PermissionError):
			edit_final_rating(apr_name, 4.6, "HR cannot edit")

		# HR-overridden 1st Reviewer (outside tree) sees employee on Screen 7
		frappe.set_user(self.outsider_user)
		outsider_rows = get_final_kra_report_data(frappe._dict({"appraisal_cycle": cycle.name}))
		self.assertEqual(len(outsider_rows), 0)
		with self.assertRaises(frappe.PermissionError):
			edit_final_rating(apr_name, 4.7, "Unauthorized edit")

		# Verify no-2nd-Reviewer promotion auto-approval works cleanly
		frappe.set_user("Administrator")
		no2_cycle = self._create_cycle("No2nd", goal_deadline_offset=10, start_offset=400)
		no2_cycle.appraisees[0].custom_second_reporting = None
		no2_cycle.save()
		no2_cycle.create_appraisals()
		no2_apr_name = frappe.db.get_value(
			"Appraisal", {"appraisal_cycle": no2_cycle.name, "employee": self.emp}, "name"
		)
		frappe.set_user(self.emp_user)
		no2_apr = frappe.get_doc("Appraisal", no2_apr_name)
		self._add_valid_kpis(no2_apr)
		no2_apr.save()
		no2_apr.submit_goals()
		frappe.set_user(self.mgr_user)
		no2_apr = frappe.get_doc("Appraisal", no2_apr_name)
		no2_apr.approve_goals()
		frappe.set_user(self.emp_user)
		no2_apr = frappe.get_doc("Appraisal", no2_apr_name)
		for row in no2_apr.custom_pms_kpis:
			row.actual_achievement = row.target_kpi
			row.self_rating = "4"
			row.employee_justification = "Completed"
		no2_apr.save()
		no2_apr.submit_self_rating()
		frappe.set_user(self.mgr_user)
		no2_apr = frappe.get_doc("Appraisal", no2_apr_name)
		for row in no2_apr.custom_pms_kpis:
			row.manager_rating = "5"
			row.manager_remarks = "Exceeded target"
		no2_apr.custom_ready_for_promotion = "Yes"
		no2_apr.custom_requested_promotion_role = "Senior Analyst"
		no2_apr.custom_promotion_reasons = "Strong performance"
		no2_apr.save()
		no2_apr.submit_review_1()
		no2_apr.reload()
		self.assertEqual(no2_apr.custom_pms_stage, "Final Calibration")
		self.assertEqual(no2_apr.custom_reviewer_promotion_approval, "Approved")

		# HR overrides Leadership mid-cycle in Screen 1 -> syncs to open Appraisal!
		frappe.set_user(self.hr_user)
		cycle.reload()
		cycle.appraisees[0].custom_leadership_approver = self.outsider_emp
		cycle.save()

		frappe.set_user(self.outsider_user)
		res = edit_final_rating(apr_name, 4.75, "Mid-cycle leadership override calibration")
		self.assertEqual(res["custom_final_grade"], "A")

		# Screen 8: HR Admin dispatches Final Results -> creates PMS Goal Draft for next cycle
		frappe.set_user(self.hr_user)
		cycle.reload()
		first_dispatch = cycle.send_final_results_now()
		self.assertEqual(first_dispatch["sent_count"], 1)
		self.assertEqual(cycle.send_final_results_now()["sent_count"], 0)
		cycle.complete_cycle()
		self.assertEqual(cycle.status, "Completed")

		# Employee uses PMS Goal Draft ("Copy from Previous Appraisal") without altering old Appraisal
		frappe.set_user(self.emp_user)
		draft = frappe.get_doc("PMS Goal Draft", self.emp)
		self.assertEqual(draft.status, "Draft")
		draft.copy_from_previous_appraisal()
		self.assertEqual(len(draft.custom_pms_kpis), 3)

		# Next Cycle Launch auto-imports PMS Goal Draft & resets draft to empty Imported state
		frappe.set_user("Administrator")
		next_cycle = self._create_cycle("Q2Next", goal_deadline_offset=10, start_offset=120)
		next_cycle.create_appraisals()
		next_apr_name = frappe.db.get_value(
			"Appraisal", {"appraisal_cycle": next_cycle.name, "employee": self.emp}, "name"
		)
		next_apr = frappe.get_doc("Appraisal", next_apr_name)
		self.assertEqual(len(next_apr.custom_pms_kpis), 3)
		draft.reload()
		self.assertEqual(draft.status, "Imported")
		self.assertEqual(len(draft.custom_pms_kpis), 0)

	def test_03_deadline_expiry_hr_extension_and_left_employee(self):
		frappe.set_user("Administrator")
		cycle = self._create_cycle("Expired", goal_deadline_offset=-2, start_offset=250)
		cycle.create_appraisals()

		apr_name = frappe.db.get_value(
			"Appraisal", {"appraisal_cycle": cycle.name, "employee": self.emp}, "name"
		)
		self.assertTrue(apr_name, msg=f"message_log={frappe.message_log}, appraisees={len(cycle.appraisees)}")

		# Employee blocked after deadline expiry
		frappe.set_user(self.emp_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		self._add_valid_kpis(apr)
		with self.assertRaises(frappe.PermissionError):
			apr.save()

		# HR Admin grants per-employee extension -> Employee unblocked
		frappe.set_user("Administrator")
		frappe.db.set_value("Appraisal", apr_name, "custom_ext_goal_setting_deadline", add_days(today(), 5))

		frappe.set_user(self.emp_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		self._add_valid_kpis(apr)
		apr.save()
		apr.submit_goals()
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Pending Goal Approval")

		# Rejecting goals after Stage 1 deadline auto-grants grace window so employee can resubmit
		frappe.set_user("Administrator")
		frappe.db.set_value("Appraisal", apr_name, "custom_ext_goal_setting_deadline", add_days(today(), -1))
		frappe.set_user(self.mgr_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		apr.reject_goals("Adjust KPI 1")
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Goal Rejected")
		self.assertTrue(apr.custom_ext_goal_setting_deadline >= frappe.utils.getdate(today()))

		frappe.set_user(self.emp_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		apr.submit_goals()
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Pending Goal Approval")

		# Policy Option B: If employee leaves mid-cycle, edits remain blocked
		frappe.set_user("Administrator")
		frappe.db.set_value("Employee", self.emp, "status", "Left")
		frappe.set_user(self.mgr_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		with self.assertRaises(frappe.ValidationError):
			apr.approve_goals()
		frappe.db.set_value("Employee", self.emp, "status", "Active")

	def test_04_escalation_direction_cap_and_pdf_print_format(self):
		from unittest.mock import patch

		from hrms_custom.hrms_custom.utils.pms_notifications import send_pms_daily_reminders_and_results

		frappe.set_user("Administrator")
		emp4_user = _ensure_user("pms_emp4@example.com", "PMS Emp4", ["Employee"])
		emp4 = _ensure_employee("PMS-EMP4", "PMS Emp4", self.company, emp4_user, self.mgr_emp)

		cycle = self._create_cycle("EscPDF", goal_deadline_offset=10, start_offset=400)
		cycle.set(
			"appraisees",
			[
				{
					"employee": emp4,
					"custom_first_reporting": self.mgr_emp,
					"custom_second_reporting": self.rev_emp,
					"custom_leadership_approver": self.top_emp,
				}
			],
		)
		cycle.save()
		cycle.create_appraisals()
		frappe.db.set_value("Appraisal Cycle", cycle.name, "status", "In Progress")

		apr_name = frappe.db.get_value(
			"Appraisal", {"appraisal_cycle": cycle.name, "employee": emp4}, "name"
		)
		self.assertTrue(apr_name)

		try:
			# 1. Pending Review 2 overdue by esc_days (3 days): must escalate UP to Leadership (top_user),
			#    NOT down to 1st Reviewer (mgr_user)
			frappe.db.set_value(
				"Appraisal",
				apr_name,
				{
					"custom_pms_stage": "Pending Review 2",
					"custom_ext_review_2_deadline": add_days(today(), -3),
					"custom_expiry_notified_stage": "Pending Review 2",
				},
			)
			with patch("hrms_custom.hrms_custom.utils.pms_notifications._send_pms_mail", return_value=True) as mock_mail:
				send_pms_daily_reminders_and_results()
				apr_calls = [c for c in mock_mail.call_args_list if len(c.args) >= 4 and c.args[3] == apr_name]
				recipients = [c.args[0] for c in apr_calls]
				self.assertIn(self.top_user, recipients)
				self.assertNotIn(self.mgr_user, recipients)

			# 2. Overdue by esc_days + 6 (9 days): past 5-day escalation cap -> 0 escalation emails
			frappe.db.set_value(
				"Appraisal",
				apr_name,
				"custom_ext_review_2_deadline",
				add_days(today(), -9),
			)
			with patch("hrms_custom.hrms_custom.utils.pms_notifications._send_pms_mail", return_value=True) as mock_mail:
				send_pms_daily_reminders_and_results()
				apr_calls = [c for c in mock_mail.call_args_list if len(c.args) >= 4 and c.args[3] == apr_name]
				self.assertEqual(len(apr_calls), 0)

			# 3. Print Format HTML + PDF rendering
			self.assertTrue(frappe.db.exists("Print Format", "Aionion HR Appraisal Summary"))
			apr = frappe.get_doc("Appraisal", apr_name)
			self._add_valid_kpis(apr)
			apr.custom_pms_stage = "Completed"
			apr.custom_final_kra_score = 4.25
			apr.custom_final_grade = "B"
			apr.flags.ignore_pms_field_guards = True
			apr.save(ignore_permissions=True)

			html = frappe.get_print("Appraisal", apr.name, print_format="Aionion HR Appraisal Summary")
			self.assertIn("Aionion HR", html)
			self.assertIn("Revenue Growth", html)
			self.assertIn("4.25", html)
			self.assertIn("B", html)
			body_html = html.split('<div class="aionion-pms-pdf">', 1)[1].split("</div>\n\t\t</div>", 1)[0]
			self.assertNotIn("frappe", body_html.lower())

			from frappe.utils.pdf import get_pdf

			pf_html = frappe.db.get_value("Print Format", "Aionion HR Appraisal Summary", "html")
			rendered_pf = frappe.render_template(pf_html, {"doc": apr})
			pdf_bytes = get_pdf(rendered_pf)
			self.assertTrue(pdf_bytes.startswith(b"%PDF"))
			self.assertIn(b"%%EOF", pdf_bytes)
		finally:
			frappe.set_user("Administrator")

	def test_05_pms_appraisal_page_api_and_security_fixes(self):
		from hrms_custom.hrms_custom.page.pms_appraisal.pms_appraisal import (
			get_my_pms_tasks,
			get_pms_screen_data,
			run_pms_screen_action,
			save_pms_screen_draft,
		)

		frappe.set_user("Administrator")
		emp5_user = _ensure_user("pms_emp5@example.com", "PMS Emp5", ["Employee"])
		emp5 = _ensure_employee("PMS-EMP5", "PMS Emp5", self.company, emp5_user, self.mgr_emp)

		cycle = self._create_cycle("PageAPI", goal_deadline_offset=10, start_offset=550)
		cycle.set(
			"appraisees",
			[
				{
					"employee": emp5,
					"custom_first_reporting": self.mgr_emp,
					"custom_second_reporting": self.rev_emp,
					"custom_leadership_approver": self.top_emp,
				}
			],
		)
		cycle.save()
		cycle.create_appraisals()

		apr_name = frappe.db.get_value("Appraisal", {"appraisal_cycle": cycle.name, "employee": emp5}, "name")
		self.assertTrue(apr_name)

		try:
			# Bug #1: HR Admin must be strictly View-Only on dedicated screen AND cannot tamper system fields
			frappe.set_user(self.hr_user)
			hr_data = get_pms_screen_data(apr_name)
			self.assertFalse(hr_data["state"]["can_act"])
			self.assertTrue(hr_data["state"]["is_hr_view_only"])
			with self.assertRaises(frappe.PermissionError):
				save_pms_screen_draft(apr_name, {"kpis": []})

			# Bug #2 (Option A): Non-HR manager must NOT see Goal Setting appraisal in Final KRA Report
			frappe.set_user(self.mgr_user)
			mgr_report_rows = get_final_kra_report_data({"appraisal_cycle": cycle.name})
			self.assertEqual(len(mgr_report_rows), 0)
			# HR Admin sees all stages in Final KRA Report for tracking
			frappe.set_user(self.hr_user)
			hr_report_rows = get_final_kra_report_data({"appraisal_cycle": cycle.name})
			self.assertEqual(len(hr_report_rows), 1)

			# Bug #5: Self-approval reviewer assignment blocked on Appraisal Cycle
			frappe.set_user("Administrator")
			cycle.appraisees[0].custom_first_reporting = emp5
			with self.assertRaises(frappe.ValidationError):
				cycle.save()
			cycle.reload()

			# Dedicated page: Employee sees own appraisal ONLY in my_own (with needs_my_action=True), no duplicate
			frappe.set_user(emp5_user)
			tasks = get_my_pms_tasks()
			own_match = [r for r in tasks["my_own"] if r["name"] == apr_name]
			self.assertEqual(len(own_match), 1)
			self.assertTrue(own_match[0]["needs_my_action"])
			self.assertFalse(any(r["name"] == apr_name for r in tasks["action_needed"]))
			emp_data = get_pms_screen_data(apr_name)
			self.assertTrue(emp_data["state"]["can_act"])

			kpis_payload = {
				"kpis": [
					{"perspective": "Financial", "kra": "Rev", "kpi_description": "Sales", "target_kpi": 100, "weightage": 60},
					{"perspective": "Customer", "kra": "NPS", "kpi_description": "Score", "target_kpi": 10, "weightage": 40},
				]
			}
			after_submit = run_pms_screen_action(apr_name, "submit_goals", kpis_payload)
			self.assertEqual(after_submit["custom_pms_stage"], "Pending Goal Approval")

			# 1st Reviewer approves from Screen 3
			frappe.set_user(self.mgr_user)
			after_approve = run_pms_screen_action(apr_name, "approve_goals")
			self.assertEqual(after_approve["custom_pms_stage"], "Self Rating")
			self.assertEqual(after_approve["custom_goals_locked"], 1)

			# Bug #8: Negative actual_achievement rejected
			frappe.set_user(emp5_user)
			kpi_name = after_approve["kpis"][0]["name"]
			with self.assertRaises(frappe.ValidationError):
				save_pms_screen_draft(
					apr_name,
					{"kpis": [{"name": kpi_name, "actual_achievement": -5, "self_rating": "1", "employee_justification": "x"}]},
				)
		finally:
			frappe.set_user("Administrator")

	def test_06_v2_enhancements_period_optional_actual_email_log_and_hr_team(self):
		from hrms_custom.hrms_custom.page.pms_appraisal.pms_appraisal import get_my_pms_tasks
		from hrms_custom.hrms_custom.report.pms_email_log.pms_email_log import execute as exec_email_log
		from hrms_custom.hrms_custom.utils.pms_notifications import _send_pms_mail
		from hrms_custom.overrides.appraisal_cycle import _get_indian_fy_range

		frappe.set_user("Administrator")
		# 1. Indian FY bracketed cycle period auto-date resolution
		q1_start, q1_end = _get_indian_fy_range("Q1 (Apr - Jun)")
		self.assertTrue(q1_start.endswith("-04-01"))
		self.assertTrue(q1_end.endswith("-06-30"))
		fy_start, fy_end = _get_indian_fy_range("FY (Apr - Mar)")
		self.assertTrue(fy_start.endswith("-04-01"))
		self.assertTrue(fy_end.endswith("-03-31"))

		# 2. Optional Actual Achievement on Self Rating (rating + justification still mandatory)
		emp6_user = _ensure_user("pms_emp6@example.com", "PMS Emp6", ["Employee"])
		emp6 = _ensure_employee("PMS-EMP6", "PMS Emp6", self.company, emp6_user, self.mgr_emp)

		cycle = self._create_cycle("V2Test", goal_deadline_offset=10, start_offset=650)
		cycle.custom_cycle_frequency = "Quarterly (4/Year)"
		cycle.custom_cycle_period = "Q1 (Apr - Jun)"
		cycle.set(
			"appraisees",
			[
				{
					"employee": emp6,
					"custom_first_reporting": self.mgr_emp,
					"custom_second_reporting": self.rev_emp,
					"custom_leadership_approver": self.top_emp,
				}
			],
		)
		cycle.save()

		# set_employees must preserve existing HR Appraiser/Reviewer overrides
		cycle.set_employees()
		matched = [r for r in cycle.appraisees if r.employee == emp6]
		self.assertEqual(len(matched), 1)
		self.assertEqual(matched[0].custom_first_reporting, self.mgr_emp)

		cycle.create_appraisals()
		apr_name = frappe.db.get_value("Appraisal", {"appraisal_cycle": cycle.name, "employee": emp6}, "name")
		self.assertTrue(apr_name)

		# 3. Verify PMS Email Log entry created for Cycle Launch and points to /desk/pms-appraisal
		cols, rows, _msg, _chart, summary = exec_email_log({"appraisal_cycle": cycle.name})
		self.assertTrue(len(rows) >= 1)
		self.assertTrue(any(r.get("mail_type") == "Cycle Launch" and r.get("employee") == emp6 for r in rows))
		self.assertTrue(len(summary) == 5)

		# 4. Skipped - No Email logged cleanly
		ok = _send_pms_mail(
			None,
			"Test Missing Email",
			"<p>Body</p>",
			apr_name,
			mail_type="Stage Reminder",
			employee=emp6,
			appraisal_cycle=cycle.name,
			recipient_employee=emp6,
		)
		self.assertFalse(ok)
		self.assertTrue(
			frappe.db.exists(
				"PMS Email Log",
				{"appraisal": apr_name, "mail_type": "Stage Reminder", "status": "Skipped - No Email"},
			)
		)

		# 5. HR Admin inbox returns separate team_appraisals and all_appraisals buckets
		frappe.set_user(self.hr_user)
		hr_tasks = get_my_pms_tasks(cycle.name)
		self.assertIn("team_appraisals", hr_tasks)
		self.assertIn("all_appraisals", hr_tasks)

		# 6. Self-rating succeeds with actual_achievement=None when rating & justification are set
		frappe.set_user(emp6_user)
		apr = frappe.get_doc("Appraisal", apr_name)
		apr.append(
			"custom_pms_kpis",
			{"perspective": "Financial", "kra": "Revenue", "kpi_description": "Target", "target_kpi": 100, "weightage": 100},
		)
		apr.save()
		apr.submit_goals()

		frappe.set_user(self.mgr_user)
		apr.reload()
		apr.approve_goals()

		frappe.set_user(emp6_user)
		apr.reload()
		apr.custom_pms_kpis[0].actual_achievement = None
		apr.custom_pms_kpis[0].self_rating = "4"
		apr.custom_pms_kpis[0].employee_justification = "Strong qualitative delivery"
		apr.save()
		apr.submit_self_rating()
		apr.reload()
		self.assertEqual(apr.custom_pms_stage, "Pending Review 1")
		frappe.set_user("Administrator")


if __name__ == "__main__":
	unittest.main()
