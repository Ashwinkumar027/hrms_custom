from unittest.mock import patch
import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import get_datetime, getdate

from hrms_custom.api.leave_application import get_doc_permissions
from hrms_custom.api.workflow import get_transitions
from hrms_custom.hrms_custom.utils.late_lop_engine import evaluate_cycle
from hrms_custom.overrides.attendance_request import get_attendance_request_checkins


class TestStage3Phase2(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _orig_get_single_value = frappe.db.get_single_value

        def _no_geo(doctype, fieldname, *args, **kwargs):
            if doctype == "HR Settings" and fieldname == "allow_geolocation_tracking":
                return 0
            return _orig_get_single_value(doctype, fieldname, *args, **kwargs)

        cls._geo_patch = patch.object(frappe.db, "get_single_value", side_effect=_no_geo)
        cls._geo_patch.start()
        cls.addClassCleanup(cls._geo_patch.stop)
        frappe.set_user("Administrator")

        cls.tag = "S3P2"
        cls.company = "AIONION CAPITAL (Demo)" if frappe.db.exists("Company", "AIONION CAPITAL (Demo)") else frappe.db.get_value("Company", {}, "name")
        cls.holiday_list = f"_Test_{cls.tag}_HolidayList"
        if not frappe.db.exists("Holiday List", cls.holiday_list):
            frappe.get_doc({
                "doctype": "Holiday List",
                "holiday_list_name": cls.holiday_list,
                "from_date": "2026-01-01",
                "to_date": "2026-12-31",
            }).insert(ignore_permissions=True)

        # Users: employee & leave approver
        cls.approver_email = f"test_{cls.tag.lower()}_approver@example.com"
        cls.emp_email = f"test_{cls.tag.lower()}_emp@example.com"
        for email in (cls.approver_email, cls.emp_email):
            if not frappe.db.exists("User", email):
                u = frappe.get_doc({
                    "doctype": "User",
                    "email": email,
                    "first_name": email.split("@")[0],
                    "enabled": 1,
                    "user_type": "System User",
                    "roles": [{"role": "Employee"}, {"role": "Leave Approver"}],
                })
                u.insert(ignore_permissions=True)

        # Day shift (09:00 - 18:00, half-day threshold 6h, absent threshold 3h, grace 15m, limit 30m)
        cls.day_shift = f"_Test_{cls.tag}_DayShift"
        if not frappe.db.exists("Shift Type", cls.day_shift):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": cls.day_shift,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "enable_auto_attendance": 1,
                "working_hours_threshold_for_half_day": 6.0,
                "working_hours_threshold_for_absent": 3.0,
                "enable_late_entry_marking": 1,
                "late_entry_grace_period": 15,
                "custom_late_entry_grace_days": 5,
                "custom_late_entry_grace_day_time_limit": 30,
                "holiday_list": cls.holiday_list,
            }).insert(ignore_permissions=True)

        # Night shift (22:00 - 06:00)
        cls.night_shift = f"_Test_{cls.tag}_NightShift"
        if not frappe.db.exists("Shift Type", cls.night_shift):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": cls.night_shift,
                "start_time": "22:00:00",
                "end_time": "06:00:00",
                "enable_auto_attendance": 1,
                "working_hours_threshold_for_half_day": 6.0,
                "working_hours_threshold_for_absent": 3.0,
                "holiday_list": cls.holiday_list,
            }).insert(ignore_permissions=True)

        # Employee
        cls.emp_doc = frappe.get_doc({
            "doctype": "Employee",
            "first_name": f"Test{cls.tag}",
            "last_name": "Employee",
            "gender": "Male",
            "date_of_birth": "1995-01-01",
            "date_of_joining": "2026-01-01",
            "company": cls.company,
            "status": "Active",
            "holiday_list": cls.holiday_list,
            "user_id": cls.emp_email,
            "leave_approver": cls.approver_email,
            "employee_number": f"TEST-{cls.tag}-001",
            "custom_roles_responsibilities": "Testing",
            "ctc": 500000,
        }).insert(ignore_permissions=True)
        cls.emp = cls.emp_doc.name

        # Active Shift Assignment (day shift)
        cls.sa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": cls.emp,
            "shift_type": cls.day_shift,
            "start_date": "2026-12-01",
            "end_date": "2026-12-31",
            "status": "Active",
        }).insert(ignore_permissions=True)
        cls.sa.submit()

        # Ensure open payroll period / no lock on 2026-12-08
        cls.test_date = "2026-12-08"

        # Employee-level Attendance Reason Allocations so company monthly limits don't block tests
        for rtype in ("Work From Home Allowance", "Missed Attendance", "On Duty"):
            if frappe.db.exists("Attendance Reason Type", rtype):
                alloc = frappe.get_doc({
                    "doctype": "Attendance Reason Allocation",
                    "applies_to": "Employee",
                    "employee": cls.emp,
                    "company": cls.company,
                    "attendance_reason_type": rtype,
                    "effective_from": "2026-01-01",
                    "effective_to": "2026-12-31",
                    "period_start_day": 26,
                    "monthly_limit": 20,
                }).insert(ignore_permissions=True)
                alloc.submit()

    def setUp(self):
        super().setUp()
        frappe.set_user("Administrator")

    def _make_arq(self, reason="Regularization", from_time=None, to_time=None, **kwargs):
        data = {
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": self.company,
            "from_date": self.test_date,
            "to_date": self.test_date,
            "reason": reason,
            "explanation": "Phase 2 test",
            **kwargs,
        }
        if from_time is not None:
            data["custom_from_time"] = from_time
        if to_time is not None:
            data["custom_to_time"] = to_time
        return frappe.get_doc(data).insert(ignore_permissions=True)

    # ---- Item 4: Workflow transitions & permissions ----

    def test_01_leave_approver_gets_approve_reject_transitions_and_submit_perm(self):
        req = self._make_arq(reason="Work From Home", from_date="2026-12-01", to_date="2026-12-01")
        req.workflow_state = "Pending Approval"
        req.save(ignore_permissions=True)

        frappe.set_user(self.approver_email)
        perms = get_doc_permissions("Attendance Request", req.name)
        transitions = [t.get("action") for t in get_transitions(req)]
        self.assertEqual(perms["permissions"].get("submit"), 1)
        self.assertIn("Approve", transitions)
        self.assertIn("Reject", transitions)

    def test_02_self_approver_does_not_get_approve_reject_transitions(self):
        req = self._make_arq(reason="Work From Home", from_date="2026-12-02", to_date="2026-12-02")
        req.workflow_state = "Pending Approval"
        req.save(ignore_permissions=True)

        frappe.set_user(self.emp_email)
        transitions = [t.get("action") for t in get_transitions(req)]
        self.assertNotIn("Approve", transitions)
        self.assertNotIn("Reject", transitions)

    # ---- Item 5: Punch history endpoint ----

    def test_03_get_attendance_request_checkins_returns_all_punches_with_auto_closed_flag(self):
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{self.test_date} 09:05:00"),
            "log_type": "IN",
        }).insert(ignore_permissions=True)
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{self.test_date} 13:00:00"),
            "log_type": "OUT",
        }).insert(ignore_permissions=True)
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{self.test_date} 14:00:00"),
            "log_type": "IN",
        }).insert(ignore_permissions=True)
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{self.test_date} 23:59:00"),
            "log_type": "OUT",
            "custom_auto_closed": 1,
        }).insert(ignore_permissions=True)

        punches = get_attendance_request_checkins(self.emp, self.test_date, self.test_date)
        self.assertEqual(len(punches), 4)
        self.assertEqual([p["log_type"] for p in punches], ["IN", "OUT", "IN", "OUT"])
        self.assertEqual(punches[3]["custom_auto_closed"], 1)

    # ---- Item 6: From Time & To Time ----

    def test_04_regularization_and_on_duty_require_from_to_time_but_wfh_does_not(self):
        with self.assertRaises(frappe.ValidationError):
            self._make_arq(reason="Regularization", from_date="2026-12-03", to_date="2026-12-03")
        with self.assertRaises(frappe.ValidationError):
            self._make_arq(reason="On Duty", from_date="2026-12-03", to_date="2026-12-03")

        wfh = self._make_arq(reason="Work From Home", from_date="2026-12-03", to_date="2026-12-03")
        wfh.submit()
        att = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": "2026-12-03", "docstatus": 1},
            ["status", "attendance_request", "custom_attendance_request"],
            as_dict=True,
        )
        self.assertEqual(att.status, "Work From Home")
        self.assertEqual(att.attendance_request, wfh.name)

    def test_05_day_shift_rejects_to_time_lte_from_time_but_night_shift_allows(self):
        with self.assertRaises(frappe.ValidationError):
            self._make_arq(reason="Regularization", from_date="2026-12-04", to_date="2026-12-04", from_time="18:00:00", to_time="09:00:00")

        # Switch to night shift for November date
        sa_night = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": self.emp,
            "shift_type": self.night_shift,
            "start_date": "2026-11-01",
            "end_date": "2026-11-30",
            "status": "Active",
        }).insert(ignore_permissions=True)
        sa_night.submit()

        req = self._make_arq(
            reason="Regularization",
            from_date="2026-11-10",
            to_date="2026-11-10",
            from_time="22:00:00",
            to_time="06:00:00",
        )
        self.assertEqual(req.half_day, 0)

    def test_06_working_hours_threshold_determines_present_vs_half_day_and_blocks_below_absent(self):
        # Below absent threshold (2h < 3h) -> blocked
        with self.assertRaisesRegex(frappe.ValidationError, "below the absent threshold"):
            self._make_arq(reason="Regularization", from_date="2026-12-10", to_date="2026-12-10", from_time="09:00:00", to_time="11:00:00")

        # Between absent and half-day threshold (4.5h) -> Half Day
        req_hd = self._make_arq(reason="Regularization", from_date="2026-12-10", to_date="2026-12-10", from_time="09:00:00", to_time="13:30:00")
        self.assertEqual(req_hd.half_day, 1)
        req_hd.submit()
        att = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": "2026-12-10", "docstatus": 1},
            ["status", "half_day_status", "leave_type", "working_hours"],
            as_dict=True,
        )
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertEqual(att.leave_type, "Loss of Pay")
        self.assertAlmostEqual(att.working_hours, 4.5, places=2)

    def test_07_approval_preserves_existing_punches_and_sets_both_links(self):
        d = "2026-12-07"
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d,
            "status": "Absent",
            "company": self.company,
            "shift": self.day_shift,
            "in_time": get_datetime(f"{d} 09:10:00"),
            "out_time": None,
        }).insert(ignore_permissions=True)
        att.submit()

        req = self._make_arq(reason="Regularization", from_date=d, to_date=d, from_time="09:00:00", to_time="17:00:00")
        req.submit()
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(get_datetime(att.in_time), get_datetime(f"{d} 09:10:00"))
        self.assertEqual(get_datetime(att.out_time), get_datetime(f"{d} 17:00:00"))
        self.assertAlmostEqual(att.working_hours, 8.0, places=2)
        self.assertEqual(att.attendance_request, req.name)
        self.assertEqual(att.custom_attendance_request, req.name)

    def test_08_half_day_request_cancel_reverts_attendance_and_clears_both_links(self):
        d = "2026-12-08"
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d,
            "status": "Absent",
            "company": self.company,
            "shift": self.day_shift,
        }).insert(ignore_permissions=True)
        att.submit()

        req = self._make_arq(reason="Regularization", from_date=d, to_date=d, from_time="09:00:00", to_time="13:30:00")
        req.submit()
        att.reload()
        self.assertEqual(att.status, "Half Day")

        req.cancel()
        att.reload()
        self.assertEqual(att.status, "Absent")
        self.assertIsNone(att.leave_type)
        self.assertIsNone(att.half_day_status)
        self.assertIsNone(att.attendance_request)
        self.assertIsNone(att.custom_attendance_request)

    def test_09_late_lop_engine_does_not_excuse_regularization_on_duty_or_wfh(self):
        d = "2026-12-09"
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d,
            "status": "Present",
            "company": self.company,
            "shift": self.day_shift,
            "in_time": get_datetime(f"{d} 09:40:00"),
            "out_time": get_datetime(f"{d} 18:10:00"),
        }).insert(ignore_permissions=True)
        att.submit()

        req = self._make_arq(reason="Work From Home", from_date=d, to_date=d)
        req.submit()

        evaluate_cycle(self.emp, getdate("2026-11-26"), getdate("2026-12-25"), apply=True)
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.custom_late_lop_applied, 1)

    def test_10_on_duty_merges_with_real_punches_and_excuses_contiguous_late_in(self):
        d = "2026-12-11"
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 10:30:00"),
            "log_type": "IN",
        }).insert(ignore_permissions=True)
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 18:00:00"),
            "log_type": "OUT",
        }).insert(ignore_permissions=True)
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d,
            "status": "Half Day",
            "half_day_status": "Absent",
            "leave_type": "Loss of Pay",
            "custom_late_lop_applied": 1,
            "company": self.company,
            "shift": self.day_shift,
            "in_time": get_datetime(f"{d} 10:30:00"),
            "out_time": get_datetime(f"{d} 18:00:00"),
            "working_hours": 7.5,
        }).insert(ignore_permissions=True)
        att.submit()

        req = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="09:00:00", to_time="10:30:00")
        self.assertEqual(req.half_day, 0)
        req.submit()
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(get_datetime(att.in_time), get_datetime(f"{d} 10:30:00"))
        self.assertEqual(get_datetime(att.out_time), get_datetime(f"{d} 18:00:00"))
        self.assertAlmostEqual(att.working_hours, 9.0, places=2)

        evaluate_cycle(self.emp, getdate("2026-11-26"), getdate("2026-12-25"), apply=True)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)

    def test_11_disjoint_on_duty_does_not_excuse_late_in(self):
        d = "2026-12-14"
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 10:30:00"),
            "log_type": "IN",
        }).insert(ignore_permissions=True)
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 18:00:00"),
            "log_type": "OUT",
        }).insert(ignore_permissions=True)
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d,
            "status": "Absent",
            "company": self.company,
            "shift": self.day_shift,
            "in_time": get_datetime(f"{d} 10:30:00"),
            "out_time": get_datetime(f"{d} 18:00:00"),
        }).insert(ignore_permissions=True)
        att.submit()

        req = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="09:00:00", to_time="09:30:00")
        req.submit()
        evaluate_cycle(self.emp, getdate("2026-11-26"), getdate("2026-12-25"), apply=True)
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.custom_late_lop_applied, 1)

    def test_12_on_duty_ignores_auto_closed_out_when_merging_hours(self):
        d = "2026-12-04"
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 10:30:00"),
            "log_type": "IN",
        }).insert(ignore_permissions=True)
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 23:59:00"),
            "log_type": "OUT",
            "custom_auto_closed": 1,
        }).insert(ignore_permissions=True)

        with self.assertRaisesRegex(frappe.ValidationError, "below the absent threshold"):
            self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="09:00:00", to_time="10:30:00")

    def test_13_on_duty_merges_cross_midnight_punches(self):
        if not frappe.db.exists(
            "Shift Assignment",
            {"employee": self.emp, "shift_type": self.night_shift, "docstatus": 1},
        ):
            sa_night = frappe.get_doc({
                "doctype": "Shift Assignment",
                "employee": self.emp,
                "shift_type": self.night_shift,
                "start_date": "2026-11-01",
                "end_date": "2026-11-30",
                "status": "Active",
            }).insert(ignore_permissions=True)
            sa_night.submit()

        d = "2026-11-12"
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime("2026-11-12 23:30:00"),
            "log_type": "IN",
        }).insert(ignore_permissions=True)
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime("2026-11-13 06:00:00"),
            "log_type": "OUT",
        }).insert(ignore_permissions=True)

        req = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="22:00:00", to_time="23:30:00")
        self.assertEqual(req.half_day, 0)
