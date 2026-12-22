# Copyright (c) 2026, Aionion Capital and Contributors
# See license.txt

import datetime

import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import add_days, get_datetime, getdate

from hrms_custom.api.pwa_sync import _compute_day_late_status
from hrms_custom.hrms_custom.report.employee_checkin_summary.employee_checkin_summary import (
	_compute_arrival_status,
)
from hrms_custom.hrms_custom.utils.late_lop_engine import evaluate_cycle
from hrms_custom.overrides.attendance_request import (
	sync_approved_permission_for_employee_date,
)

TEST_COMPANY = "_Test Preapproval Company"
TEST_COMPANY_ABBR = "_TPC"
HOLIDAY_LIST_NAME = "_Test Preapproval Holiday List"
SHIFT_TYPE_NAME = "_Test Preapproval Shift"


class TestAttendanceRequestPermissionPreapproval(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls._created_reason_types = []
		cls._created_reasons = []

		if not frappe.db.exists("Company", TEST_COMPANY):
			frappe.get_doc(
				{
					"doctype": "Company",
					"company_name": TEST_COMPANY,
					"abbr": TEST_COMPANY_ABBR,
					"default_currency": "INR",
					"country": "India",
				}
			).insert(ignore_permissions=True)

		if not frappe.db.exists("Holiday List", HOLIDAY_LIST_NAME):
			frappe.get_doc(
				{
					"doctype": "Holiday List",
					"holiday_list_name": HOLIDAY_LIST_NAME,
					"from_date": "2026-01-01",
					"to_date": "2026-12-31",
					"country": "India",
				}
			).insert(ignore_permissions=True)

		if not frappe.db.exists(
			"Holiday List Assignment",
			{"applicable_for": "Company", "assigned_to": TEST_COMPANY, "docstatus": 1},
		):
			frappe.get_doc(
				{
					"doctype": "Holiday List Assignment",
					"applicable_for": "Company",
					"assigned_to": TEST_COMPANY,
					"holiday_list": HOLIDAY_LIST_NAME,
					"from_date": "2026-01-01",
					"docstatus": 1,
				}
			).insert(ignore_permissions=True)

		if not frappe.db.exists("Shift Type", SHIFT_TYPE_NAME):
			frappe.get_doc(
				{
					"doctype": "Shift Type",
					"name": SHIFT_TYPE_NAME,
					"shift_type_name": SHIFT_TYPE_NAME,
					"start_time": "09:00:00",
					"end_time": "18:00:00",
					"enable_auto_attendance": 1,
					"enable_late_entry_marking": 1,
					"late_entry_grace_period": 10,
					"enable_early_exit_marking": 1,
					"early_exit_grace_period": 10,
					"working_hours_calculation_based_on": "First Check-in and Last Check-out",
					"working_hours_threshold_for_half_day": 5.0,
					"working_hours_threshold_for_absent": 2.0,
					"begin_check_in_before_shift_start_time": 120,
					"allow_check_out_after_shift_end_time": 120,
					"holiday_list": HOLIDAY_LIST_NAME,
				}
			).insert(ignore_permissions=True)

		if not frappe.db.exists("Attendance Reason Type", "Permission"):
			frappe.get_doc(
				{
					"doctype": "Attendance Reason Type",
					"name": "Permission",
					"type_name": "Permission",
					"attendance_behavior": "Tags Existing Attendance",
					"is_active": 1,
				}
			).insert(ignore_permissions=True)
			cls._created_reason_types.append("Permission")

		for r_name in ("Late In", "Early Out"):
			if not frappe.db.exists("Attendance Reason", r_name):
				frappe.get_doc(
					{
						"doctype": "Attendance Reason",
						"name": r_name,
						"reason_name": r_name,
						"attendance_reason_type": "Permission",
						"is_active": 1,
					}
				).insert(ignore_permissions=True)
				cls._created_reasons.append(r_name)

		frappe.db.delete("Attendance Reason Allocation", {"company": TEST_COMPANY})
		frappe.get_doc(
			{
				"doctype": "Attendance Reason Allocation",
				"applies_to": "Company",
				"company": TEST_COMPANY,
				"attendance_reason_type": "Permission",
				"effective_from": "2026-04-01",
				"monthly_limit": 5,
				"period_start_day": 26,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)

		cls.company = TEST_COMPANY
		cls.shift_type = SHIFT_TYPE_NAME
		cls.late_in_reason = "Late In"
		cls.early_out_reason = "Early Out"
		frappe.clear_cache()

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		for name in frappe.get_all("Attendance Request", filters={"company": TEST_COMPANY}, pluck="name"):
			doc = frappe.get_doc("Attendance Request", name)
			if doc.docstatus == 1:
				doc.cancel()
			doc.delete(force=True)
		for att in frappe.get_all("Attendance", filters={"company": TEST_COMPANY}, pluck="name"):
			adoc = frappe.get_doc("Attendance", att)
			if adoc.docstatus == 1:
				adoc.cancel()
			adoc.delete(force=True)
		frappe.db.delete("Employee Checkin", {"shift": SHIFT_TYPE_NAME})
		frappe.db.delete("Attendance Reason Allocation", {"company": TEST_COMPANY})
		frappe.db.delete("Holiday List Assignment", {"assigned_to": TEST_COMPANY})
		frappe.db.delete("Shift Assignment", {"company": TEST_COMPANY})
		for r_name in cls._created_reasons:
			if frappe.db.exists("Attendance Reason", r_name):
				frappe.delete_doc("Attendance Reason", r_name, force=True, ignore_permissions=True)
		for rt in cls._created_reason_types:
			if frappe.db.exists("Attendance Reason Type", rt):
				frappe.delete_doc("Attendance Reason Type", rt, force=True, ignore_permissions=True)
		for emp in frappe.get_all("Employee", filters={"company": TEST_COMPANY}, pluck="name"):
			frappe.delete_doc("Employee", emp, force=True, ignore_permissions=True)
		if frappe.db.exists("Shift Type", SHIFT_TYPE_NAME):
			frappe.delete_doc("Shift Type", SHIFT_TYPE_NAME, force=True, ignore_permissions=True)
		if frappe.db.exists("Holiday List", HOLIDAY_LIST_NAME):
			frappe.delete_doc("Holiday List", HOLIDAY_LIST_NAME, force=True, ignore_permissions=True)
		if frappe.db.exists("Company", TEST_COMPANY):
			frappe.delete_doc("Company", TEST_COMPANY, force=True, ignore_permissions=True)
		super().tearDownClass()

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.employee = self._create_employee()
		self.test_date = getdate("2026-11-16")
		self._assign_shift(self.employee, self.test_date)

	def _create_employee(self):
		emp_id = f"EMP-PRE-{frappe.generate_hash(length=6)}"
		doc = frappe.get_doc(
			{
				"doctype": "Employee",
				"employee": emp_id,
				"employee_number": emp_id,
				"first_name": "PreApproval",
				"last_name": emp_id,
				"employee_name": f"PreApproval {emp_id}",
				"company": self.company,
				"gender": "Female",
				"date_of_birth": "1995-01-01",
				"date_of_joining": "2025-01-01",
				"status": "Active",
				"ctc": 500000,
				"custom_roles_responsibilities": "Test Role",
				"holiday_list": HOLIDAY_LIST_NAME,
				"default_shift": self.shift_type,
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name

	def _assign_shift(self, employee, att_date):
		frappe.get_doc(
			{
				"doctype": "Shift Assignment",
				"employee": employee,
				"company": self.company,
				"shift_type": self.shift_type,
				"start_date": add_days(att_date, -5),
				"end_date": add_days(att_date, 20),
				"status": "Active",
			}
		).insert(ignore_permissions=True).submit()

	def _make_request(self, reason="Late In", att_date=None, explanation="Personal work"):
		d = att_date or self.test_date
		doc = frappe.get_doc(
			{
				"doctype": "Attendance Request",
				"employee": self.employee,
				"company": self.company,
				"from_date": d,
				"to_date": d,
				"reason": reason,
				"explanation": explanation,
			}
		)
		doc.insert(ignore_permissions=True)
		return doc

	def _approve_request(self, doc):
		doc.submit()
		if doc.meta.has_field("workflow_state"):
			frappe.db.set_value("Attendance Request", doc.name, "workflow_state", "Approved")
			doc.reload()
		return doc

	def _make_checkin(self, log_type, time_str, att_date=None):
		d = getdate(att_date or self.test_date)
		dt = datetime.datetime.combine(d, datetime.time.fromisoformat(time_str))
		return frappe.get_doc(
			{
				"doctype": "Employee Checkin",
				"employee": self.employee,
				"log_type": log_type,
				"time": dt,
				"shift": self.shift_type,
				"latitude": 13.0827,
				"longitude": 80.2707,
			}
		).insert(ignore_permissions=True)

	def _make_attendance(self, status, att_date=None, in_time=None, out_time=None, late_entry=0, working_hours=0.0):
		d = getdate(att_date or self.test_date)
		payload = {
			"doctype": "Attendance",
			"employee": self.employee,
			"company": self.company,
			"attendance_date": d,
			"status": status,
			"shift": self.shift_type,
			"late_entry": late_entry,
			"working_hours": working_hours,
		}
		if in_time:
			payload["in_time"] = datetime.datetime.combine(d, datetime.time.fromisoformat(in_time))
		if out_time:
			payload["out_time"] = datetime.datetime.combine(d, datetime.time.fromisoformat(out_time))
		doc = frappe.get_doc(payload)
		doc.insert(ignore_permissions=True)
		doc.submit()
		return doc

	def test_preapply_preapprove_backfill_and_attendance_sync(self):
		# Employee applies Late In before checking in
		req = self._make_request(reason=self.late_in_reason)
		self.assertEqual(req.docstatus, 0)
		self.assertEqual(float(req.custom_permission_hours or 0), 0.0)
		self.assertFalse(req.custom_permission_from_time)
		self.assertFalse(req.custom_permission_to_time)

		# Leave Approver pre-approves before Attendance exists
		self._approve_request(req)
		self.assertEqual(req.docstatus, 1)

		# Employee later checks in 45 mins late -> Employee Checkin.after_insert backfills window
		self._make_checkin("IN", "09:45:00")
		req.reload()
		self.assertIn("09:10:00", str(req.custom_permission_from_time))
		expected_to = datetime.datetime.combine(self.test_date, datetime.time(9, 45, 0))
		self.assertLessEqual(
			abs((get_datetime(req.custom_permission_to_time) - expected_to).total_seconds()),
			2.0,
		)
		self.assertAlmostEqual(float(req.custom_permission_hours), 35.0 / 60.0, places=2)

		# End of day Attendance is submitted -> Attendance.on_submit syncs permission tags
		att = self._make_attendance(
			status="Present",
			in_time="09:45:00",
			out_time="18:05:00",
			late_entry=1,
			working_hours=8.33,
		)
		att.reload()
		self.assertEqual(int(att.custom_permission_regularized or 0), 1)
		self.assertEqual(att.custom_permission_type, "Late In")
		self.assertEqual(att.attendance_request, req.name)

	def test_duplicate_permission_blocked_before_checkin_and_on_submit(self):
		req1 = self._make_request(reason=self.late_in_reason)

		# Second pending Late In on the same day must be blocked
		with self.assertRaises(frappe.ValidationError):
			self._make_request(reason=self.late_in_reason)

		# Different permission type (Early Out) on the same day must also be blocked
		with self.assertRaises(frappe.ValidationError):
			self._make_request(reason=self.early_out_reason)

		# Cancelling a submitted request allows applying again
		self._approve_request(req1)
		req1.cancel()
		req2 = self._make_request(reason=self.late_in_reason)
		self.assertEqual(req2.docstatus, 0)

	def test_preapply_blocked_when_on_time_punch_or_absent_exists(self):
		# On-time IN punch already exists -> 0 gap -> Late In rejected
		self._make_checkin("IN", "08:55:00")
		with self.assertRaises(frappe.ValidationError):
			self._make_request(reason=self.late_in_reason)

		# Absent Attendance already submitted on another date -> Late In rejected
		absent_date = add_days(self.test_date, 1)
		self._make_attendance(status="Absent", att_date=absent_date)
		with self.assertRaises(frappe.ValidationError):
			self._make_request(reason=self.late_in_reason, att_date=absent_date)

	def test_preapproved_late_in_without_checkin_never_tags_or_reports_regularized(self):
		req = self._make_request(reason=self.late_in_reason)
		self._approve_request(req)

		# Employee never checks in; Attendance marked Absent
		att = self._make_attendance(status="Absent")
		att.reload()
		self.assertEqual(int(att.custom_permission_regularized or 0), 0)
		self.assertFalse(att.attendance_request)

		# Explicit sync call must also refuse Absent rows
		sync_approved_permission_for_employee_date(self.employee, self.test_date, attendance_doc=att)
		att.reload()
		self.assertEqual(int(att.custom_permission_regularized or 0), 0)

		# Report arrival status must NOT return "Regularized"
		shift_meta = frappe._dict(
			{
				"start_time": datetime.timedelta(hours=9),
				"enable_late_entry_marking": 1,
				"late_entry_grace_period": 10,
			}
		)
		arrival_status = _compute_arrival_status(
			first_in=None,
			log_date=self.test_date,
			shift=self.shift_type,
			shift_meta=shift_meta,
			att=frappe._dict(
				{
					"status": "Absent",
					"custom_permission_regularized": att.custom_permission_regularized,
					"custom_permission_type": att.custom_permission_type,
				}
			),
			approved_reason="Late In",
		)
		self.assertEqual(arrival_status, "Missing In")

		# PWA status must NOT return "Regularized" when first_in is missing / Absent
		pwa_status = _compute_day_late_status(
			self.test_date,
			{
				"first_in": None,
				"attendance_name": att.name,
				"requests": [{"status": "Approved", "reason": "Late In"}],
			},
			{"start_time": datetime.timedelta(hours=9), "late_grace": 10},
		)
		self.assertIsNone(pwa_status)

	def test_half_day_reversal_and_late_lop_excused_for_preapproved_permission(self):
		req = self._make_request(reason=self.late_in_reason)
		self._approve_request(req)

		# Employee arrives 1 hour late (09:00 -> 10:00) and works 4.5h (threshold is 5.0h -> Half Day)
		self._make_checkin("IN", "10:00:00")
		self._make_checkin("OUT", "14:30:00")
		att = self._make_attendance(
			status="Half Day",
			in_time="10:00:00",
			out_time="14:30:00",
			late_entry=1,
			working_hours=4.5,
		)
		att.reload()
		self.assertEqual(int(att.custom_permission_regularized or 0), 1)
		self.assertEqual(att.custom_permission_type, "Late In")
		self.assertEqual(att.status, "Present")

		# Evaluate late/LOP cycle -> pre-approved Late In must excuse late entry (no grace/LOP)
		evaluate_cycle(self.employee, add_days(self.test_date, -5), add_days(self.test_date, 5))
		att.reload()
		self.assertEqual(int(att.custom_late_grace_used or 0), 0)
		self.assertEqual(int(att.custom_late_lop_applied or 0), 0)

	def test_cancel_preapproved_permission_before_and_after_attendance(self):
		req1 = self._make_request(reason=self.late_in_reason)
		self._approve_request(req1)
		# Cancel before Attendance exists
		req1.cancel()
		self.assertEqual(req1.docstatus, 2)

		# Re-apply, pre-approve, sync Attendance, then cancel -> clears tags
		d2 = add_days(self.test_date, 2)
		req2 = self._make_request(reason=self.late_in_reason, att_date=d2)
		self._approve_request(req2)
		self._make_checkin("IN", "09:30:00", att_date=d2)
		att2 = self._make_attendance(
			status="Present",
			att_date=d2,
			in_time="09:30:00",
			out_time="18:00:00",
			late_entry=1,
			working_hours=8.5,
		)
		att2.reload()
		self.assertEqual(int(att2.custom_permission_regularized or 0), 1)

		req2.reload()
		req2.cancel()
		att2.reload()
		self.assertEqual(int(att2.custom_permission_regularized or 0), 0)
		self.assertFalse(att2.custom_permission_type)
		self.assertFalse(att2.attendance_request)
