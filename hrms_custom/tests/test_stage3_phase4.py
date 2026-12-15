from unittest.mock import patch
import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import add_days, get_datetime, getdate, nowdate

from hrms_custom.api.team_attendance import get_team_attendance_status
from hrms_custom.hrms_custom.utils.force_absent_missing_checkout import execute as force_absent_execute
from hrms_custom.hrms_custom.utils.missing_attendance_email import _is_shift_unprocessed
from hrms_custom.hrms_custom.utils.stage3_diagnostics import run_stage3_diagnostics


class TestStage3Phase4(IntegrationTestCase):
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
        cls.tag = "S3P4"
        cls.company = "AIONION CAPITAL (Demo)" if frappe.db.exists("Company", "AIONION CAPITAL (Demo)") else frappe.db.get_value("Company", {}, "name")
        cls.holiday_list = f"_Test_{cls.tag}_HolidayList"
        if not frappe.db.exists("Holiday List", cls.holiday_list):
            frappe.get_doc({
                "doctype": "Holiday List",
                "holiday_list_name": cls.holiday_list,
                "from_date": "2026-01-01",
                "to_date": "2026-12-31",
            }).insert(ignore_permissions=True)

        cls.shift_name = f"_Test_{cls.tag}_Shift"
        if not frappe.db.exists("Shift Type", cls.shift_name):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": cls.shift_name,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "enable_auto_attendance": 1,
                "enable_late_entry_marking": 1,
                "late_entry_grace_period": 16,
                "last_sync_of_checkin": get_datetime("2026-12-10 23:00:00"),
                "holiday_list": cls.holiday_list,
            }).insert(ignore_permissions=True)

        cls.mgr_email = f"mgr_{cls.tag.lower()}@example.com"
        if not frappe.db.exists("User", cls.mgr_email):
            frappe.get_doc({
                "doctype": "User",
                "email": cls.mgr_email,
                "first_name": f"Mgr{cls.tag}",
                "enabled": 1,
                "user_type": "System User",
                "roles": [{"role": "Employee"}, {"role": "Leave Approver"}],
            }).insert(ignore_permissions=True)

        cls.mgr_doc = frappe.get_doc({
            "doctype": "Employee",
            "first_name": f"Mgr{cls.tag}",
            "last_name": "Manager",
            "gender": "Female",
            "date_of_birth": "1990-01-01",
            "date_of_joining": "2026-01-01",
            "company": cls.company,
            "status": "Active",
            "user_id": cls.mgr_email,
            "holiday_list": cls.holiday_list,
            "employee_number": f"TEST-{cls.tag}-MGR",
            "custom_roles_responsibilities": "Manager",
            "ctc": 900000,
        }).insert(ignore_permissions=True)

        cls.emp_doc = frappe.get_doc({
            "doctype": "Employee",
            "first_name": f"Emp{cls.tag}",
            "last_name": "Tester",
            "gender": "Male",
            "date_of_birth": "1995-01-01",
            "date_of_joining": "2026-01-01",
            "company": cls.company,
            "status": "Active",
            "reports_to": cls.mgr_doc.name,
            "holiday_list": cls.holiday_list,
            "employee_number": f"TEST-{cls.tag}-001",
            "custom_roles_responsibilities": "Testing",
            "ctc": 500000,
        }).insert(ignore_permissions=True)
        cls.emp = cls.emp_doc.name

        cls.sa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": cls.emp,
            "shift_type": cls.shift_name,
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "status": "Active",
        }).insert(ignore_permissions=True)
        cls.sa.submit()

    def test_01_is_shift_unprocessed_returns_true_when_auto_attendance_job_stopped(self):
        job_name = frappe.db.get_value(
            "Scheduled Job Type",
            {"method": "hrms.hr.doctype.shift_type.shift_type.process_auto_attendance_for_all_shifts"},
            "name",
        )
        if not job_name:
            job_doc = frappe.get_doc({
                "doctype": "Scheduled Job Type",
                "method": "hrms.hr.doctype.shift_type.shift_type.process_auto_attendance_for_all_shifts",
                "frequency": "Hourly",
                "stopped": 1,
            }).insert(ignore_permissions=True)
            job_name = job_doc.name
        else:
            frappe.db.set_value("Scheduled Job Type", job_name, "stopped", 1)

        self.assertTrue(_is_shift_unprocessed(self.shift_name, "2026-12-09"))

    def test_02_team_attendance_exact_grace_cutoff_is_late_in(self):
        d = "2026-12-08"
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{d} 09:16:00"),
            "log_type": "IN",
            "shift": self.shift_name,
            "shift_start": get_datetime(f"{d} 09:00:00"),
        }).insert(ignore_permissions=True)

        frappe.set_user(self.mgr_email)
        try:
            res = get_team_attendance_status(date=d)
        finally:
            frappe.set_user("Administrator")
        emp_rows = [r for r in res.get("employees", []) if r.get("employee") == self.emp]
        self.assertEqual(len(emp_rows), 1)
        self.assertEqual(emp_rows[0]["category"], "Late In")

    def test_03_force_absent_skips_rows_older_than_lower_bound(self):
        old_date = add_days(getdate(nowdate()), -90)
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": old_date,
            "status": "Present",
            "company": self.company,
            "shift": self.shift_name,
        }).insert(ignore_permissions=True)
        att.submit()
        ck = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{old_date} 23:59:00"),
            "log_type": "OUT",
            "custom_auto_closed": 1,
        }).insert(ignore_permissions=True)
        frappe.db.set_value("Employee Checkin", ck.name, "attendance", att.name)

        with patch("hrms_custom.hrms_custom.utils.force_absent_missing_checkout.frappe.db.commit"):
            force_absent_execute()
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_absent_due_to_missing_checkout or 0, 0)

    def test_04_process_auto_attendance_outer_error_handling_continues_on_failure(self):
        import hrms.hr.doctype.shift_type.shift_type as st_mod
        from hrms_custom.monkey_patches import apply as apply_patches

        apply_patches()
        calls = []

        def fake_process(self_doc):
            calls.append(self_doc.name)
            if len(calls) == 1:
                raise RuntimeError("Simulated shift failure")

        orig = st_mod.ShiftType.process_auto_attendance
        st_mod.ShiftType.process_auto_attendance = fake_process
        try:
            with patch("frappe.db.rollback") as mock_rb, patch("frappe.log_error"):
                st_mod.process_auto_attendance_for_all_shifts()
                self.assertGreaterEqual(mock_rb.call_count, 1)
        finally:
            st_mod.ShiftType.process_auto_attendance = orig

        self.assertGreaterEqual(len(calls), 2)

    def test_05_stage3_diagnostics_dry_run_and_backfill(self):
        d = "2026-12-07"
        req = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": self.company,
            "from_date": d,
            "to_date": d,
            "reason": "Work From Home",
            "explanation": "Diagnostics test",
        }).insert(ignore_permissions=True)
        req.submit()
        att_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": d, "docstatus": 1},
            "name",
        )
        frappe.db.set_value("Attendance", att_name, "attendance_request", None)

        dry = run_stage3_diagnostics(apply=False)
        self.assertIn("previous_cycle", dry)
        self.assertIn("double_in_days", dry)
        self.assertIn("force_absent_on_approved_requests", dry)
        self.assertTrue(any(r["att"] == att_name for r in dry["missing_attendance_request_links"]))

        applied = run_stage3_diagnostics(apply=True)
        self.assertGreaterEqual(applied["backfilled_links"], 1)
        self.assertEqual(frappe.db.get_value("Attendance", att_name, "attendance_request"), req.name)
