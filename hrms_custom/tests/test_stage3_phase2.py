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

    # ---- Priority 1 bug regression tests (#1-#8, #10, #17) ----

    def test_14_legacy_on_duty_without_times_excused_by_late_lop_engine(self):
        d = "2026-12-04"
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d,
            "status": "Present",
            "company": self.company,
            "shift": self.day_shift,
            "in_time": get_datetime(f"{d} 10:15:00"),
            "out_time": get_datetime(f"{d} 23:00:00"),
            "custom_absent_due_to_missing_checkout": 1,
        }).insert(ignore_permissions=True)
        att.submit()

        req = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": self.company,
            "from_date": d,
            "to_date": d,
            "reason": "On Duty",
            "half_day": 0,
            "explanation": "Legacy OD without times",
        })
        req.flags.ignore_validate = True
        req.insert(ignore_permissions=True)
        frappe.db.set_value("Attendance Request", req.name, {"docstatus": 1, "workflow_state": "Approved"}, update_modified=False)

        evaluate_cycle(self.emp, getdate("2026-11-26"), getdate("2026-12-25"), apply=True)
        evaluate_cycle(self.emp, getdate("2026-11-26"), getdate("2026-12-25"), apply=True)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)

    def test_15_regularization_clears_half_day_status_and_sets_custom_ar_on_new_attendance(self):
        # Update path: clears half_day_status even when custom_late_lop_applied == 0
        d1 = "2026-12-15"
        att1 = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d1,
            "status": "Half Day",
            "half_day_status": "Absent",
            "leave_type": "Loss of Pay",
            "company": self.company,
            "shift": self.day_shift,
            "custom_absent_due_to_missing_checkout": 1,
            "custom_late_lop_applied": 0,
        }).insert(ignore_permissions=True)
        att1.submit()

        req1 = self._make_arq(reason="Regularization", from_date=d1, to_date=d1, from_time="09:00:00", to_time="18:00:00")
        req1.submit()
        att1.reload()
        self.assertEqual(att1.status, "Present")
        self.assertIsNone(att1.half_day_status)
        self.assertIsNone(att1.leave_type)
        self.assertEqual(att1.custom_absent_due_to_missing_checkout, 1)
        self.assertEqual(att1.custom_attendance_request, req1.name)

        # Fresh creation path (super().on_submit): populates custom_attendance_request too
        d2 = "2026-12-16"
        req2 = self._make_arq(reason="On Duty", from_date=d2, to_date=d2, from_time="09:00:00", to_time="18:00:00")
        req2.submit()
        att2 = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": d2, "docstatus": 1},
            ["attendance_request", "custom_attendance_request"],
            as_dict=True,
        )
        self.assertEqual(att2.attendance_request, req2.name)
        self.assertEqual(att2.custom_attendance_request, req2.name)

    def test_16_holiday_missing_checkout_regularized_unblocks_comp_off_and_cancel_restores_present(self):
        d = "2026-12-20"
        hl_doc = frappe.get_doc("Holiday List", self.holiday_list)
        if not any(str(h.holiday_date) == d for h in hl_doc.holidays):
            hl_doc.append("holidays", {"holiday_date": d, "description": "Test Sunday"})
            hl_doc.save(ignore_permissions=True)

        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d,
            "status": "Present",
            "working_hours": 9.0,
            "company": self.company,
            "shift": self.day_shift,
            "custom_absent_due_to_missing_checkout": 1,
        }).insert(ignore_permissions=True)
        att.submit()

        ar = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="09:00:00", to_time="18:00:00")
        ar.submit()
        att.reload()
        self.assertEqual(att.custom_attendance_request, ar.name)

        comp_type = "Compensatory Off"
        if not frappe.db.exists("Leave Type", comp_type):
            frappe.get_doc({
                "doctype": "Leave Type",
                "leave_type_name": comp_type,
                "is_compensatory": 1,
                "allow_negative": 0,
            }).insert(ignore_permissions=True)

        clr = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp,
            "leave_type": comp_type,
            "work_from_date": d,
            "work_end_date": d,
            "reason": "Worked on holiday with approved OD",
        })
        clr.insert(ignore_permissions=True)

        # Cancel AR must restore Present from snapshot (not charge 0.5 LOP on a holiday)
        ar.cancel()
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.leave_type)
        self.assertIsNone(att.half_day_status)

        # Submitted Comp-Off blocks cancelling the covering AR
        ar2 = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="09:00:00", to_time="18:00:00")
        ar2.submit()
        frappe.db.set_value("Compensatory Leave Request", clr.name, "docstatus", 1, update_modified=False)
        with self.assertRaisesRegex(frappe.ValidationError, "Compensatory Leave Request"):
            ar2.cancel()

    def test_17_present_not_downgraded_and_half_day_leave_and_draft_handled(self):
        # Full-day Present stays Present when a Half Day OD is approved
        d1 = "2026-12-17"
        att1 = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d1,
            "status": "Present",
            "half_day_status": "Absent",
            "company": self.company,
            "shift": self.day_shift,
        }).insert(ignore_permissions=True)
        att1.submit()

        req_hd = self._make_arq(reason="On Duty", from_date=d1, to_date=d1, from_time="09:00:00", to_time="13:30:00")
        self.assertEqual(req_hd.half_day, 1)
        req_hd.submit()
        att1.reload()
        self.assertEqual(att1.status, "Present")
        self.assertIsNone(att1.half_day_status)
        self.assertEqual(att1.custom_attendance_request, req_hd.name)

        # Draft Attendance gets updated AND submitted
        d2 = "2026-12-18"
        att_draft = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d2,
            "status": "Absent",
            "company": self.company,
            "shift": self.day_shift,
        }).insert(ignore_permissions=True)
        self.assertEqual(att_draft.docstatus, 0)

        req2 = self._make_arq(reason="Regularization", from_date=d2, to_date=d2, from_time="09:00:00", to_time="18:00:00")
        req2.submit()
        att_draft.reload()
        self.assertEqual(att_draft.docstatus, 1)
        self.assertEqual(att_draft.status, "Present")
        self.assertEqual(att_draft.custom_attendance_request, req2.name)

    def test_18_permission_preserves_on_duty_link_and_clears_half_day_status_and_late_lop(self):
        if frappe.db.exists("Attendance Reason Type", "Permission"):
            if not frappe.db.exists("Attendance Reason Allocation", {"employee": self.emp, "attendance_reason_type": "Permission", "docstatus": 1}):
                alloc = frappe.get_doc({
                    "doctype": "Attendance Reason Allocation",
                    "applies_to": "Employee",
                    "employee": self.emp,
                    "company": self.company,
                    "attendance_reason_type": "Permission",
                    "effective_from": "2026-01-01",
                    "effective_to": "2026-12-31",
                    "period_start_day": 26,
                    "monthly_limit": 20,
                }).insert(ignore_permissions=True)
                alloc.submit()

        d = "2026-12-21"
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

        # Pre-existing OD link must not be overwritten or cleared by Permission
        od_ar = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="10:30:00", to_time="15:00:00")
        od_ar.flags.ignore_validate = True
        frappe.db.set_value(
            "Attendance",
            att.name,
            {"attendance_request": od_ar.name, "custom_attendance_request": od_ar.name},
            update_modified=False,
        )

        perm = self._make_arq(reason="Late In", from_date=d, to_date=d)
        perm.submit()
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.half_day_status)
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.attendance_request, od_ar.name)
        self.assertEqual(att.custom_attendance_request, od_ar.name)
        self.assertEqual(att.custom_permission_request, perm.name)

        perm.cancel()
        att.reload()
        self.assertEqual(att.attendance_request, od_ar.name)
        self.assertEqual(att.custom_attendance_request, od_ar.name)

    def test_19_has_permission_string_docname_enforces_ownership(self):
        from hrms_custom.permissions.attendance_request import has_permission

        req = self._make_arq(reason="Work From Home", from_date="2026-12-23", to_date="2026-12-23")
        other_user = "test_s3p2_outsider@example.com"
        if not frappe.db.exists("User", other_user):
            frappe.get_doc({
                "doctype": "User",
                "email": other_user,
                "first_name": "Outsider",
                "enabled": 1,
                "user_type": "System User",
                "roles": [{"role": "Employee"}],
            }).insert(ignore_permissions=True)

        self.assertFalse(has_permission(req.name, "read", user=other_user))
        self.assertFalse(has_permission("HR-ARQ-DOES-NOT-EXIST", "read", user=other_user))
        self.assertTrue(has_permission(req.name, "read", user=self.emp_email))
        self.assertTrue(has_permission(req.name, "read", user=self.approver_email))

    def test_20_today_on_duty_without_open_in_blocked_and_autoclosed_hint_shown(self):
        from frappe.utils import today

        today_str = today()
        # No open IN punch today -> must NOT bypass absent threshold
        with self.assertRaisesRegex(frappe.ValidationError, "below the absent threshold"):
            self._make_arq(reason="On Duty", from_date=today_str, to_date=today_str, from_time="09:00:00", to_time="09:30:00")

        # Past date with auto-closed OUT punch -> hint tells user to apply Regularization
        d = "2026-12-02"
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 10:30:00"),
            "log_type": "IN",
        }).insert(ignore_permissions=True)
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 23:00:00"),
            "log_type": "OUT",
            "custom_auto_closed": 1,
        }).insert(ignore_permissions=True)

        with self.assertRaisesRegex(frappe.ValidationError, "auto-closed.*Regularization"):
            self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="09:00:00", to_time="10:30:00")

    def test_21_week_off_credit_allowed_on_holiday(self):
        if frappe.db.exists("Attendance Reason Type", "Week Off Credit"):
            if not frappe.db.exists("Attendance Reason Allocation", {"employee": self.emp, "attendance_reason_type": "Week Off Credit", "docstatus": 1}):
                alloc = frappe.get_doc({
                    "doctype": "Attendance Reason Allocation",
                    "applies_to": "Employee",
                    "employee": self.emp,
                    "company": self.company,
                    "attendance_reason_type": "Week Off Credit",
                    "effective_from": "2026-01-01",
                    "effective_to": "2026-12-31",
                    "period_start_day": 26,
                    "monthly_limit": 20,
                }).insert(ignore_permissions=True)
                alloc.submit()

        d = "2026-12-27"
        hl_doc = frappe.get_doc("Holiday List", self.holiday_list)
        if not any(str(h.holiday_date) == d for h in hl_doc.holidays):
            hl_doc.append("holidays", {"holiday_date": d, "description": "Test Weekly Off"})
            hl_doc.save(ignore_permissions=True)

        req = self._make_arq(reason="Week Off Credit", from_date=d, to_date=d)
        self.assertEqual(req.include_holidays, 1)

    def test_22_lop_email_and_cycle_summary_do_not_label_regularized_half_day_as_missing_checkout(self):
        from hrms_custom.api.pwa_sync import get_my_attendance_cycle_summary
        from hrms_custom.hrms_custom.utils.lop_summary_email import _annotate_lop_records

        d = "2026-12-22"
        req = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="09:00:00", to_time="13:30:00")
        req.submit()
        att = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": d, "docstatus": 1},
            ["name", "attendance_date", "status", "leave_type", "half_day_status", "in_time", "out_time", "leave_application", "shift", "attendance_request", "custom_attendance_request", "custom_late_lop_applied"],
            as_dict=True,
        )
        frappe.db.set_value("Attendance", att.name, "custom_absent_due_to_missing_checkout", 1, update_modified=False)
        att["custom_absent_due_to_missing_checkout"] = 1

        recs = [att]
        _annotate_lop_records(recs, self.emp)
        self.assertEqual(recs[0]["lop_reason"], "Half-Day On Duty / Regularization")

        frappe.set_user(self.emp_email)
        summary = get_my_attendance_cycle_summary(ref_date=d)
        self.assertEqual(summary["missing_checkout_lop_days"], 0.0)

    def test_23_auto_closed_out_time_replaced_while_preserving_real_in_time(self):
        d = "2026-10-15"
        if not frappe.db.exists("Shift Assignment", {"employee": self.emp, "shift_type": self.day_shift, "start_date": "2026-10-01", "docstatus": 1}):
            sa = frappe.get_doc({
                "doctype": "Shift Assignment",
                "employee": self.emp,
                "company": self.company,
                "shift_type": self.day_shift,
                "start_date": "2026-10-01",
                "end_date": "2026-10-31",
                "status": "Active",
            }).insert(ignore_permissions=True)
            sa.submit()
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 09:20:00"),
            "log_type": "IN",
        }).insert(ignore_permissions=True)
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 23:00:00"),
            "log_type": "OUT",
            "custom_auto_closed": 1,
        }).insert(ignore_permissions=True)
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": d,
            "status": "Half Day",
            "half_day_status": "Absent",
            "leave_type": "Loss of Pay",
            "company": self.company,
            "shift": self.day_shift,
            "in_time": get_datetime(f"{d} 09:20:00"),
            "out_time": get_datetime(f"{d} 23:00:00"),
            "custom_absent_due_to_missing_checkout": 1,
        }).insert(ignore_permissions=True)
        att.submit()

        req = self._make_arq(reason="Regularization", from_date=d, to_date=d, from_time="09:00:00", to_time="18:00:00")
        req.submit()
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(get_datetime(att.in_time), get_datetime(f"{d} 09:20:00"))
        self.assertEqual(get_datetime(att.out_time), get_datetime(f"{d} 18:00:00"))
        self.assertAlmostEqual(att.working_hours, 9.0, places=2)

    def test_24_new_doc_with_rejected_workflow_state_still_validated(self):
        with self.assertRaises(frappe.ValidationError):
            doc = frappe.get_doc({
                "doctype": "Attendance Request",
                "employee": self.emp,
                "company": self.company,
                "reason": "Regularization",
                "from_date": "2026-11-17",
                "to_date": "2026-11-18",
                "workflow_state": "Rejected",
                "explanation": "Bypass attempt",
            })
            doc.insert(ignore_permissions=True)

    def test_25_post_midnight_night_shift_slice_computes_next_day(self):
        if not frappe.db.exists("Shift Assignment", {"employee": self.emp, "shift_type": self.night_shift, "docstatus": 1}):
            sa = frappe.get_doc({
                "doctype": "Shift Assignment",
                "employee": self.emp,
                "company": self.company,
                "shift_type": self.night_shift,
                "start_date": "2026-11-01",
                "end_date": "2026-11-30",
                "status": "Active",
            }).insert(ignore_permissions=True)
            sa.submit()
        req = self._make_arq(
            reason="Regularization",
            from_date="2026-11-18",
            to_date="2026-11-18",
            from_time="01:00:00",
            to_time="05:00:00",
        )
        from_dt, to_dt, hours = req._compute_from_to_window()
        self.assertEqual(str(from_dt), "2026-11-19 01:00:00")
        self.assertEqual(str(to_dt), "2026-11-19 05:00:00")
        self.assertAlmostEqual(hours, 4.0, places=2)

    def test_26_permission_does_not_block_on_duty_overlap_and_null_shift_is_caught(self):
        if frappe.db.exists("Attendance Reason Type", "Permission"):
            if not frappe.db.exists("Attendance Reason Allocation", {"employee": self.emp, "attendance_reason_type": "Permission", "docstatus": 1}):
                alloc = frappe.get_doc({
                    "doctype": "Attendance Reason Allocation",
                    "applies_to": "Employee",
                    "employee": self.emp,
                    "company": self.company,
                    "attendance_reason_type": "Permission",
                    "effective_from": "2026-01-01",
                    "effective_to": "2026-12-31",
                    "period_start_day": 26,
                    "monthly_limit": 20,
                }).insert(ignore_permissions=True)
                alloc.submit()

        d = "2026-11-19"
        perm = self._make_arq(reason="Late In", from_date=d, to_date=d)
        self.assertTrue(perm.name)

        # On Duty on the same day as Late In must NOT be blocked by overlap
        od = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="09:00:00", to_time="17:00:00")
        self.assertTrue(od.name)

        # A second non-permission AR with shift=NULL on od's date MUST be blocked by overlap
        frappe.db.set_value("Attendance Request", od.name, "shift", None, update_modified=False)
        with self.assertRaises(frappe.ValidationError):
            self._make_arq(reason="Work From Home", from_date=d, to_date=d)

    def test_27_missing_attendance_email_skips_active_ar_and_allocated_reasons_respects_date(self):
        from hrms_custom.api.attendance import get_allocated_reasons
        from hrms_custom.hrms_custom.utils.missing_attendance_email import _has_active_attendance_request

        d = "2026-11-17"
        self.assertFalse(_has_active_attendance_request(self.emp, d))
        self._make_arq(reason="Work From Home", from_date=d, to_date=d)
        self.assertTrue(_has_active_attendance_request(self.emp, d))

        # Past reference_date before effective_from (2026-01-01) returns no allocated reasons
        past_reasons = get_allocated_reasons(employee=self.emp, reference_date="2025-01-15")
        self.assertEqual(past_reasons, [])

    def test_28_on_duty_bridges_unpaired_morning_in_and_clears_missing_checkout(self):
        from hrms_custom.overrides.attendance_request import _get_shift_doc

        d = "2026-12-25"
        day_shift = _get_shift_doc(self.emp, d).name
        ck_in = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "log_type": "IN",
            "time": f"{d} 08:59:00",
        })
        ck_in.flags.ignore_validate = True
        ck_in.insert(ignore_permissions=True)
        ck_out = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "log_type": "OUT",
            "time": f"{d} 23:30:00",
            "custom_auto_closed": 1,
        })
        ck_out.flags.ignore_validate = True
        ck_out.insert(ignore_permissions=True)

        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "company": self.company,
            "attendance_date": d,
            "status": "Half Day",
            "half_day_status": "Absent",
            "leave_type": "Loss of Pay",
            "shift": day_shift,
            "in_time": f"{d} 08:59:00",
            "out_time": f"{d} 23:30:00",
            "custom_absent_due_to_missing_checkout": 1,
        })
        att.flags.ignore_validate = True
        att.insert(ignore_permissions=True)
        att.submit()

        req = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="11:00:00", to_time="18:01:00")
        self.assertEqual(req.half_day, 0)
        req.submit()

        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.half_day_status)
        self.assertIsNone(att.leave_type)
        self.assertGreaterEqual(float(att.working_hours), 9.0)
        self.assertEqual(str(att.out_time), f"{d} 18:01:00")
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 0)

        req.cancel()
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)

    def test_29_daytime_shift_blocks_am_pm_typo_but_allows_evening_on_duty(self):
        d = "2026-12-19"
        with self.assertRaises(frappe.ValidationError) as ctx1:
            self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="04:00:00", to_time="06:00:00")
        self.assertIn("AM/PM", str(ctx1.exception))

        with self.assertRaises(frappe.ValidationError) as ctx2:
            self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="02:00:00", to_time="09:00:00")
        self.assertIn("AM/PM", str(ctx2.exception))

        evening = self._make_arq(reason="On Duty", from_date=d, to_date=d, from_time="16:00:00", to_time="20:00:00")
        self.assertTrue(evening.name)

    def test_30_half_day_leave_with_real_in_and_missing_out_stays_present(self):
        from hrms_custom.overrides.attendance_request import _get_shift_doc

        d_with_in = "2026-12-22"
        d_no_in = "2026-12-24"
        day_shift = _get_shift_doc(self.emp, d_with_in).name
        leave_type = frappe.db.get_value("Leave Type", {"is_lwp": 0, "is_compensatory": 0}, "name") or "Casual Leave"

        for d, add_in in ((d_with_in, True), (d_no_in, False)):
            la = frappe.get_doc({
                "doctype": "Leave Application",
                "employee": self.emp,
                "company": self.company,
                "leave_type": leave_type,
                "from_date": d,
                "to_date": d,
                "half_day": 1,
                "half_day_date": d,
                "total_leave_days": 0.5,
                "status": "Approved",
            })
            la.flags.ignore_validate = True
            la.insert(ignore_permissions=True)
            if la.docstatus == 0:
                la.submit()
            att_name = frappe.db.get_value("Attendance", {"employee": self.emp, "attendance_date": d, "docstatus": 1}, "name")
            frappe.db.set_value("Attendance", att_name, {"half_day_status": "Absent", "custom_absent_due_to_missing_checkout": 1})
            if add_in:
                ck_in = frappe.get_doc({
                    "doctype": "Employee Checkin",
                    "employee": self.emp,
                    "log_type": "IN",
                    "time": f"{d} 09:05:00",
                })
                ck_in.flags.ignore_validate = True
                ck_in.insert(ignore_permissions=True)
                ck_out = frappe.get_doc({
                    "doctype": "Employee Checkin",
                    "employee": self.emp,
                    "log_type": "OUT",
                    "time": f"{d} 23:30:00",
                    "custom_auto_closed": 1,
                })
                ck_out.flags.ignore_validate = True
                ck_out.insert(ignore_permissions=True)

            shift_doc = frappe.get_doc("Shift Type", day_shift)
            shift_doc._preserve_half_day_leave_with_checkin(self.emp, d)

            att = frappe.get_doc("Attendance", att_name)
            if add_in:
                self.assertEqual(att.half_day_status, "Present")
                self.assertEqual(att.custom_absent_due_to_missing_checkout, 0)
            else:
                self.assertEqual(att.half_day_status, "Absent")

    def test_31_early_out_reverses_half_day_regularization_on_missing_checkout(self):
        from hrms_custom.overrides.attendance_request import _get_shift_doc

        d = "2026-12-26"
        day_shift = _get_shift_doc(self.emp, d).name
        if frappe.db.exists("Attendance Reason Type", "Permission"):
            if not frappe.db.exists("Attendance Reason Allocation", {"employee": self.emp, "attendance_reason_type": "Permission", "docstatus": 1}):
                alloc = frappe.get_doc({
                    "doctype": "Attendance Reason Allocation",
                    "applies_to": "Employee",
                    "employee": self.emp,
                    "company": self.company,
                    "attendance_reason_type": "Permission",
                    "effective_from": "2026-01-01",
                    "effective_to": "2026-12-31",
                    "period_start_day": 26,
                    "monthly_limit": 20,
                }).insert(ignore_permissions=True)
                alloc.submit()

        ck_in = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "log_type": "IN",
            "time": f"{d} 09:13:00",
        })
        ck_in.flags.ignore_validate = True
        ck_in.insert(ignore_permissions=True)
        ck_out = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "log_type": "OUT",
            "time": f"{d} 23:30:00",
            "custom_auto_closed": 1,
        })
        ck_out.flags.ignore_validate = True
        ck_out.insert(ignore_permissions=True)

        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "company": self.company,
            "attendance_date": d,
            "status": "Half Day",
            "half_day_status": "Absent",
            "leave_type": "Loss of Pay",
            "shift": day_shift,
            "in_time": f"{d} 09:13:00",
            "out_time": f"{d} 23:30:00",
            "custom_absent_due_to_missing_checkout": 1,
        })
        att.flags.ignore_validate = True
        att.insert(ignore_permissions=True)
        att.submit()

        # Half-Day Regularization (5.28h < 6h test threshold) replaces auto-closed OUT with 14:30:00
        reg = self._make_arq(reason="Regularization", from_date=d, to_date=d, from_time="09:13:00", to_time="14:30:00")
        reg.submit()
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(str(att.out_time), f"{d} 14:30:00")

        # Approving Early Out permission (2h capped credit -> 7.28h >= 6h) reverses Half Day -> Present
        eo = self._make_arq(reason="Early Out", from_date=d, to_date=d)
        eo.submit()
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.half_day_status)
        self.assertIsNone(att.leave_type)
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 0)

        # Cancelling Early Out restores Half Day + custom_absent_due_to_missing_checkout=1
        eo.cancel()
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)
