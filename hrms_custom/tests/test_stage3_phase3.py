import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import get_datetime

from hrms_custom.hrms_custom.utils.grace_lop_email import send_grace_lop_emails
from hrms_custom.hrms_custom.utils.lop_summary_email import (
    _already_queued as lop_already_queued,
    _build_body as lop_build_body,
    _calculate_lop_days,
    _get_lop_records,
    _get_lwp_leave_types,
    _process_employee as lop_process_employee,
)


class TestStage3Phase3(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")

        cls.tag = "S3P3"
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
                "late_entry_grace_period": 15,
                "custom_late_entry_grace_days": 5,
                "custom_late_entry_grace_day_time_limit": 30,
                "holiday_list": cls.holiday_list,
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
            "company_email": f"mgr_{cls.tag.lower()}@example.com",
            "holiday_list": cls.holiday_list,
            "employee_number": f"TEST-{cls.tag}-MGR",
            "custom_roles_responsibilities": "Manager",
            "ctc": 900000,
        }).insert(ignore_permissions=True)

        cls.emp_doc = frappe.get_doc({
            "doctype": "Employee",
            "first_name": f"Emp{cls.tag}",
            "last_name": "Worker",
            "gender": "Male",
            "date_of_birth": "1995-01-01",
            "date_of_joining": "2026-01-01",
            "company": cls.company,
            "status": "Active",
            "company_email": f"emp_{cls.tag.lower()}@example.com",
            "reports_to": cls.mgr_doc.name,
            "holiday_list": cls.holiday_list,
            "employee_number": f"TEST-{cls.tag}-EMP",
            "custom_roles_responsibilities": "Testing",
            "ctc": 500000,
        }).insert(ignore_permissions=True)
        cls.emp = cls.emp_doc.name

        cls.sa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": cls.emp,
            "shift_type": cls.shift_name,
            "start_date": "2026-10-01",
            "end_date": "2026-12-31",
            "status": "Active",
        }).insert(ignore_permissions=True)
        cls.sa.submit()

    def _make_att(self, att_date, status="Present", in_hms="09:20:00", out_hms="18:10:00", **kwargs):
        doc = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "attendance_date": att_date,
            "status": status,
            "company": self.company,
            "shift": self.shift_name,
            "in_time": get_datetime(f"{att_date} {in_hms}") if in_hms else None,
            "out_time": get_datetime(f"{att_date} {out_hms}") if out_hms else None,
            **kwargs,
        }).insert(ignore_permissions=True)
        doc.submit()
        return doc

    def test_01_skips_when_disabled_or_before_start_date(self):
        frappe.db.set_single_value("HR Settings", "custom_enable_grace_lop_email", 0)
        res = send_grace_lop_emails(attendance_date="2026-12-08", employee=self.emp)
        self.assertEqual(res.get("skipped_reason"), "disabled_in_hr_settings")

        frappe.db.set_single_value("HR Settings", "custom_enable_grace_lop_email", 1)
        frappe.db.set_single_value("HR Settings", "custom_grace_lop_email_start_date", "2026-12-10")
        res2 = send_grace_lop_emails(attendance_date="2026-12-08", employee=self.emp)
        self.assertEqual(res2.get("skipped_reason"), "before_start_date")

    def test_02_grace_consumed_email_shows_used_and_remaining_and_employee_only(self):
        frappe.db.set_single_value("HR Settings", "custom_enable_grace_lop_email", 1)
        frappe.db.set_single_value("HR Settings", "custom_grace_lop_email_start_date", "2026-12-01")
        self._make_att("2026-12-01", status="Present", in_hms="09:20:00", custom_late_grace_used=1)

        res = send_grace_lop_emails(attendance_date="2026-12-01", employee=self.emp)
        self.assertEqual(res["queued"], 1)
        eq = frappe.get_all(
            "Email Queue",
            filters={"reference_doctype": "Employee", "reference_name": self.emp},
            fields=["name", "message"],
            order_by="creation desc",
            limit=1,
        )
        self.assertEqual(len(eq), 1)
        self.assertIn("1 / 5", eq[0].message)
        self.assertIn("4", eq[0].message)
        recipients = frappe.get_all("Email Queue Recipient", filters={"parent": eq[0].name}, pluck="recipient")
        self.assertEqual(recipients, [f"emp_{self.tag.lower()}@example.com"])

    def test_03_grace_exhausted_6th_late_day_lists_grace_dates(self):
        frappe.db.set_single_value("HR Settings", "custom_enable_grace_lop_email", 1)
        frappe.db.set_single_value("HR Settings", "custom_grace_lop_email_start_date", "2026-12-01")
        for d in ("2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"):
            self._make_att(d, status="Present", in_hms="09:20:00", custom_late_grace_used=1)
        self._make_att(
            "2026-12-09",
            status="Half Day",
            half_day_status="Absent",
            leave_type="Loss of Pay",
            in_hms="09:20:00",
            custom_late_lop_applied=1,
            custom_late_grace_used=0,
        )

        res = send_grace_lop_emails(attendance_date="2026-12-09", employee=self.emp)
        self.assertEqual(res["queued"], 1)
        eq = frappe.get_all(
            "Email Queue",
            filters={"reference_doctype": "Employee", "reference_name": self.emp},
            fields=["message"],
            order_by="creation desc",
            limit=1,
        )
        self.assertIn("Half Day", eq[0].message)
        self.assertIn("02-12-2026", eq[0].message)

    def test_04_beyond_time_limit_half_day_lop_email(self):
        frappe.db.set_single_value("HR Settings", "custom_enable_grace_lop_email", 1)
        frappe.db.set_single_value("HR Settings", "custom_grace_lop_email_start_date", "2026-12-01")
        self._make_att(
            "2026-12-10",
            status="Half Day",
            half_day_status="Absent",
            leave_type="Loss of Pay",
            in_hms="09:40:00",
            custom_late_lop_applied=1,
            custom_late_grace_used=0,
        )
        res = send_grace_lop_emails(attendance_date="2026-12-10", employee=self.emp)
        self.assertEqual(res["queued"], 1)

    def test_05_never_emails_for_missing_checkout_or_out_time_null(self):
        frappe.db.set_single_value("HR Settings", "custom_enable_grace_lop_email", 1)
        frappe.db.set_single_value("HR Settings", "custom_grace_lop_email_start_date", "2026-12-01")
        # out_time IS NULL
        self._make_att("2026-12-11", status="Present", in_hms="09:20:00", out_hms=None, custom_late_grace_used=1)
        res1 = send_grace_lop_emails(attendance_date="2026-12-11", employee=self.emp)
        self.assertEqual(res1["queued"], 0)

        # custom_absent_due_to_missing_checkout = 1
        self._make_att(
            "2026-12-12",
            status="Half Day",
            half_day_status="Absent",
            leave_type="Loss of Pay",
            in_hms="09:20:00",
            out_hms="23:59:00",
            custom_absent_due_to_missing_checkout=1,
            custom_late_lop_applied=0,
        )
        res2 = send_grace_lop_emails(attendance_date="2026-12-12", employee=self.emp)
        self.assertEqual(res2["queued"], 0)

    def test_06_dedupe_prevents_second_email_for_same_employee_and_date(self):
        frappe.db.set_single_value("HR Settings", "custom_enable_grace_lop_email", 1)
        frappe.db.set_single_value("HR Settings", "custom_grace_lop_email_start_date", "2026-12-01")
        self._make_att("2026-12-14", status="Present", in_hms="09:20:00", custom_late_grace_used=1)

        res1 = send_grace_lop_emails(attendance_date="2026-12-14", employee=self.emp)
        res2 = send_grace_lop_emails(attendance_date="2026-12-14", employee=self.emp)
        self.assertEqual(res1["queued"], 1)
        self.assertEqual(res2["queued"], 0)

    def test_07_lop_summary_counts_half_day_as_0_5_and_dedupe_works(self):
        self._make_att("2026-11-02", status="Absent", in_hms=None, out_hms=None)
        self._make_att(
            "2026-11-03",
            status="Half Day",
            half_day_status="Absent",
            leave_type="Loss of Pay",
            in_hms="09:40:00",
            custom_late_lop_applied=1,
        )
        self._make_att(
            "2026-11-04",
            status="Half Day",
            half_day_status="Absent",
            leave_type="Loss of Pay",
            in_hms="09:05:00",
            out_hms="23:59:00",
            custom_absent_due_to_missing_checkout=1,
        )
        self._make_att("2026-11-05", status="Present", in_hms="09:20:00", custom_late_grace_used=1)

        lwp_types = _get_lwp_leave_types()
        records = _get_lop_records(self.emp, "2026-10-26", "2026-11-25", lwp_types)
        self.assertEqual(_calculate_lop_days(records), 2.0)

        self.assertFalse(lop_already_queued(self.emp))
        ok = lop_process_employee(self.emp_doc, "2026-10-26", "2026-11-25", lwp_types)
        self.assertTrue(ok)
        self.assertTrue(lop_already_queued(self.emp))

        eq = frappe.get_all(
            "Email Queue",
            filters={"reference_doctype": "Employee", "reference_name": self.emp},
            fields=["message"],
            order_by="creation desc",
            limit=1,
        )
        self.assertIn("2.0", eq[0].message)
        self.assertIn("Missing Check-out", eq[0].message)
        self.assertIn("1 / 5", eq[0].message)
