from datetime import datetime
import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import get_datetime, getdate

from hrms_custom.hrms_custom.utils.late_lop_engine import evaluate_cycle

TEST_COMPANY = "_Test Late LOP Company"
TEST_COMPANY_ABBR = "_TLLC"
HOLIDAY_LIST_NAME = "_Test Late LOP Holiday List"
SHIFT_MAIN = "_Test Late LOP Shift"
SHIFT_DISABLED = "_Test Late LOP Disabled Shift"

EMP_USER = "test_late_lop_emp@example.com"
EMP_ID = "EMP-G6B1-001"

CYCLE_START = "2026-10-26"
CYCLE_END = "2026-11-25"


class TestLateLopEngine(IntegrationTestCase):
    """Integration tests (T1-T14) for late_lop_engine.evaluate_cycle."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")

        if not frappe.db.exists("Company", TEST_COMPANY):
            frappe.get_doc({
                "doctype": "Company",
                "company_name": TEST_COMPANY,
                "abbr": TEST_COMPANY_ABBR,
                "default_currency": "INR",
                "country": "India",
            }).insert(ignore_permissions=True)

        if not frappe.db.exists("Holiday List", HOLIDAY_LIST_NAME):
            frappe.get_doc({
                "doctype": "Holiday List",
                "holiday_list_name": HOLIDAY_LIST_NAME,
                "from_date": "2026-01-01",
                "to_date": "2026-12-31",
                "country": "India",
            }).insert(ignore_permissions=True)

        if not frappe.db.exists(
            "Holiday List Assignment",
            {"applicable_for": "Company", "assigned_to": TEST_COMPANY, "docstatus": 1},
        ):
            hla = frappe.get_doc({
                "doctype": "Holiday List Assignment",
                "applicable_for": "Company",
                "assigned_to": TEST_COMPANY,
                "holiday_list": HOLIDAY_LIST_NAME,
                "from_date": "2026-01-01",
            })
            hla.insert(ignore_permissions=True)
            hla.submit()

        if not frappe.db.exists("Shift Type", SHIFT_MAIN):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": SHIFT_MAIN,
                "shift_type_name": SHIFT_MAIN,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "enable_late_entry_marking": 1,
                "late_entry_grace_period": 16,
                "custom_late_entry_grace_days": 5,
                "custom_late_entry_grace_day_time_limit": 31,
                "working_hours_threshold_for_half_day": 8,
                "holiday_list": HOLIDAY_LIST_NAME,
                "enable_auto_attendance": 0,
            }).insert(ignore_permissions=True)

        if not frappe.db.exists("Shift Type", SHIFT_DISABLED):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": SHIFT_DISABLED,
                "shift_type_name": SHIFT_DISABLED,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "enable_late_entry_marking": 0,
                "late_entry_grace_period": 16,
                "custom_late_entry_grace_days": 5,
                "custom_late_entry_grace_day_time_limit": 31,
                "working_hours_threshold_for_half_day": 8,
                "holiday_list": HOLIDAY_LIST_NAME,
                "enable_auto_attendance": 0,
            }).insert(ignore_permissions=True)

        if not frappe.db.exists("User", EMP_USER):
            u = frappe.get_doc({
                "doctype": "User",
                "email": EMP_USER,
                "first_name": "LateLop",
                "enabled": 1,
                "user_type": "System User",
            })
            u.insert(ignore_permissions=True)
            u.add_roles("Employee", "Employee Self Service")

        existing_emp = frappe.db.get_value("Employee", {"user_id": EMP_USER}, "name")
        if existing_emp:
            cls.emp = existing_emp
        else:
            emp_doc = frappe.get_doc({
                "doctype": "Employee",
                "employee": EMP_ID,
                "first_name": "LateLop",
                "last_name": "Tester",
                "company": TEST_COMPANY,
                "status": "Active",
                "date_of_joining": "2026-01-01",
                "date_of_birth": "1990-01-01",
                "gender": "Male",
                "employee_number": EMP_ID,
                "custom_roles_responsibilities": "Test Roles",
                "ctc": 500000,
                "user_id": EMP_USER,
                "default_shift": SHIFT_MAIN,
                "holiday_list": HOLIDAY_LIST_NAME,
            }).insert(ignore_permissions=True, ignore_mandatory=True)
            cls.emp = emp_doc.name

        if not frappe.db.exists("Shift Assignment", {"employee": cls.emp, "shift_type": SHIFT_MAIN, "docstatus": 1}):
            sa = frappe.get_doc({
                "doctype": "Shift Assignment",
                "employee": cls.emp,
                "shift_type": SHIFT_MAIN,
                "company": TEST_COMPANY,
                "start_date": "2026-10-01",
                "status": "Active",
            })
            sa.insert(ignore_permissions=True)
            sa.submit()

        frappe.db.commit()

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        cls._cleanup_records()
        for sa in frappe.get_all("Shift Assignment", filters={"employee": cls.emp}, pluck="name"):
            doc = frappe.get_doc("Shift Assignment", sa)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
        if getattr(cls, "emp", None) and frappe.db.exists("Employee", cls.emp):
            frappe.db.delete("Employee", cls.emp)
        if frappe.db.exists("User", EMP_USER):
            frappe.db.delete("User", EMP_USER)
        for st in (SHIFT_MAIN, SHIFT_DISABLED):
            if frappe.db.exists("Shift Type", st):
                frappe.db.delete("Shift Type", st)
        for hla in frappe.get_all(
            "Holiday List Assignment",
            filters={"applicable_for": "Company", "assigned_to": TEST_COMPANY},
            pluck="name",
        ):
            doc = frappe.get_doc("Holiday List Assignment", hla)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
        if frappe.db.exists("Holiday List", HOLIDAY_LIST_NAME):
            frappe.db.delete("Holiday List", HOLIDAY_LIST_NAME)
        frappe.db.commit()

    @classmethod
    def _cleanup_records(cls):
        if not getattr(cls, "emp", None):
            return
        for att in frappe.get_all("Attendance", filters={"employee": cls.emp}, pluck="name"):
            doc = frappe.get_doc("Attendance", att)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
            frappe.db.delete("Version", {"ref_doctype": "Attendance", "docname": att})
            frappe.db.delete("Comment", {"reference_doctype": "Attendance", "reference_name": att})
        for ar in frappe.get_all("Attendance Request", filters={"employee": cls.emp}, pluck="name"):
            doc = frappe.get_doc("Attendance Request", ar)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
            frappe.db.delete("Version", {"ref_doctype": "Attendance Request", "docname": ar})
            frappe.db.delete("Comment", {"reference_doctype": "Attendance Request", "reference_name": ar})
        for la in frappe.get_all("Leave Application", filters={"employee": cls.emp}, pluck="name"):
            doc = frappe.get_doc("Leave Application", la)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
            frappe.db.delete("Version", {"ref_doctype": "Leave Application", "docname": la})
            frappe.db.delete("Comment", {"reference_doctype": "Leave Application", "reference_name": la})
        frappe.db.commit()

    def setUp(self):
        frappe.set_user("Administrator")
        self._cleanup_records()

    def tearDown(self):
        frappe.set_user("Administrator")
        self._cleanup_records()

    def _make_attendance(
        self,
        att_date,
        in_time_hms="09:00:00",
        out_time_hms="18:00:00",
        working_hours=9.0,
        status="Present",
        shift=SHIFT_MAIN,
        leave_type=None,
        leave_application=None,
        half_day_status=None,
    ):
        att = frappe.new_doc("Attendance")
        att.employee = self.emp
        att.company = TEST_COMPANY
        att.attendance_date = att_date
        att.status = status
        att.shift = shift
        if in_time_hms is not None:
            att.in_time = get_datetime(f"{att_date} {in_time_hms}")
        if out_time_hms is not None:
            att.out_time = get_datetime(f"{att_date} {out_time_hms}")
        if working_hours is not None:
            att.working_hours = working_hours
        if leave_type:
            att.leave_type = leave_type
        if leave_application:
            att.leave_application = leave_application
        if half_day_status:
            att.half_day_status = half_day_status
        att.insert(ignore_permissions=True)
        att.submit()
        return att

    def _make_approved_regularization(self, att_date):
        ar = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": att_date,
            "to_date": att_date,
            "reason": "Regularization",
            "explanation": "Test regularization",
        })
        ar.flags.ignore_validate = True
        ar.insert(ignore_permissions=True)
        ar.submit()
        return ar

    def _make_half_day_leave_attendance(self, att_date):
        la = frappe.new_doc("Leave Application")
        la.employee = self.emp
        la.company = TEST_COMPANY
        la.leave_type = "Loss of Pay"
        la.leave_approver = "Administrator"
        la.from_date = att_date
        la.to_date = att_date
        la.half_day = 1
        la.half_day_date = att_date
        la.insert(ignore_permissions=True)
        la.status = "Approved"
        la.submit()
        att_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": att_date, "docstatus": 1},
            "name",
        )
        if att_name:
            frappe.db.set_value(
                "Attendance",
                att_name,
                {"working_hours": 3.0, "in_time": get_datetime(f"{att_date} 09:20:00"), "out_time": get_datetime(f"{att_date} 12:20:00")},
                update_modified=False,
            )
            return frappe.get_doc("Attendance", att_name)
        return self._make_attendance(
            att_date,
            in_time_hms="09:20:00",
            out_time_hms="12:20:00",
            working_hours=3.0,
            status="Half Day",
            leave_type="Loss of Pay",
            leave_application=la.name,
            half_day_status="Present",
        )

    def test_t01_arrival_0910_no_change(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:10:00")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(len(res), 1)
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_late_grace_used, 0)
        self.assertEqual(att.custom_late_lop_applied, 0)

    def test_t02_grace_period_boundary(self):
        att_on_time = self._make_attendance("2026-11-02", in_time_hms="09:16:00")
        att_late = self._make_attendance("2026-11-03", in_time_hms="09:16:01")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 2)
        att_on_time.reload()
        att_late.reload()
        self.assertEqual(att_on_time.status, "Present")
        self.assertEqual(att_on_time.custom_late_grace_used, 0)
        self.assertEqual(att_late.status, "Present")
        self.assertEqual(att_late.custom_late_grace_used, 1)
        self.assertEqual(att_late.custom_late_lop_applied, 0)

    def test_t03_time_limit_boundary(self):
        att_within = self._make_attendance("2026-11-02", in_time_hms="09:31:00")
        att_over = self._make_attendance("2026-11-03", in_time_hms="09:31:01")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 2)
        att_within.reload()
        att_over.reload()
        self.assertEqual(att_within.status, "Present")
        self.assertEqual(att_within.custom_late_grace_used, 1)
        self.assertEqual(att_within.custom_late_lop_applied, 0)
        self.assertEqual(att_over.status, "Half Day")
        self.assertEqual(att_over.half_day_status, "Absent")
        self.assertEqual(att_over.leave_type, "Loss of Pay")
        self.assertEqual(att_over.custom_late_lop_applied, 1)
        self.assertEqual(att_over.custom_late_grace_used, 0)

    def test_t04_six_within_limit_days_first_five_grace_sixth_lop(self):
        dates = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09"]
        atts = [self._make_attendance(d, in_time_hms="09:20:00") for d in dates]
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 6)
        for att in atts[:5]:
            att.reload()
            self.assertEqual(att.status, "Present")
            self.assertEqual(att.custom_late_grace_used, 1)
            self.assertEqual(att.custom_late_lop_applied, 0)
        atts[5].reload()
        self.assertEqual(atts[5].status, "Half Day")
        self.assertEqual(atts[5].half_day_status, "Absent")
        self.assertEqual(atts[5].leave_type, "Loss of Pay")
        self.assertEqual(atts[5].custom_late_lop_applied, 1)
        self.assertEqual(atts[5].custom_late_grace_used, 0)

    def test_t05_six_days_created_out_of_order_earliest_five_use_grace(self):
        dates_insert_order = ["2026-11-09", "2026-11-04", "2026-11-06", "2026-11-02", "2026-11-05", "2026-11-03"]
        by_date = {}
        for d in dates_insert_order:
            by_date[d] = self._make_attendance(d, in_time_hms="09:20:00")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 6)
        for d in ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]:
            by_date[d].reload()
            self.assertEqual(by_date[d].status, "Present")
            self.assertEqual(by_date[d].custom_late_grace_used, 1)
            self.assertEqual(by_date[d].custom_late_lop_applied, 0)
        by_date["2026-11-09"].reload()
        self.assertEqual(by_date["2026-11-09"].status, "Half Day")
        self.assertEqual(by_date["2026-11-09"].custom_late_lop_applied, 1)
        self.assertEqual(by_date["2026-11-09"].custom_late_grace_used, 0)

    def test_t06_approved_regularization_excuses_late_and_uses_no_grace(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:25:00")
        self._make_approved_regularization("2026-11-02")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 1)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_late_grace_used, 0)
        self.assertEqual(att.custom_late_lop_applied, 0)

    def test_t07_recompute_after_earlier_regularization_reverses_sixth_day(self):
        dates = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09"]
        atts = [self._make_attendance(d, in_time_hms="09:20:00") for d in dates]
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        atts[5].reload()
        self.assertEqual(atts[5].status, "Half Day")
        self.assertEqual(atts[5].custom_late_lop_applied, 1)

        self._make_approved_regularization("2026-11-02")
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        atts[5].reload()
        self.assertEqual(atts[5].status, "Present")
        self.assertIsNone(atts[5].leave_type)
        self.assertIsNone(atts[5].half_day_status)
        self.assertEqual(atts[5].custom_late_lop_applied, 0)
        self.assertEqual(atts[5].custom_late_grace_used, 1)

    def test_t08_half_day_leave_untouched_even_below_hours_threshold(self):
        att = self._make_half_day_leave_attendance("2026-11-02")
        before = (att.status, att.half_day_status, att.leave_type, att.custom_late_lop_applied, att.custom_late_grace_used)
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 1)
        att.reload()
        after = (att.status, att.half_day_status, att.leave_type, att.custom_late_lop_applied, att.custom_late_grace_used)
        self.assertEqual(before, after)

    def test_t09_half_day_from_hours_gets_lop_no_flags_no_second_penalty(self):
        att = self._make_attendance(
            "2026-11-02",
            in_time_hms="09:40:00",
            out_time_hms="14:00:00",
            working_hours=4.33,
            status="Half Day",
            half_day_status="Absent",
        )
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 1)
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertEqual(att.leave_type, "Loss of Pay")
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)

    def test_t10_apply_twice_is_idempotent(self):
        self._make_attendance("2026-11-02", in_time_hms="09:20:00")
        self._make_attendance("2026-11-03", in_time_hms="09:40:00")
        first = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertTrue(any(r.get("changed") for r in first))
        second = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(second), 2)
        self.assertFalse(any(r.get("changed") for r in second))

    def test_t11_dry_run_writes_nothing(self):
        att1 = self._make_attendance("2026-11-02", in_time_hms="09:20:00")
        att2 = self._make_attendance("2026-11-03", in_time_hms="09:40:00")
        before_1 = (att1.status, att1.leave_type, att1.half_day_status, att1.custom_late_lop_applied, att1.custom_late_grace_used)
        before_2 = (att2.status, att2.leave_type, att2.half_day_status, att2.custom_late_lop_applied, att2.custom_late_grace_used)

        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=False)
        self.assertTrue(any(r.get("changed") for r in res))

        att1.reload()
        att2.reload()
        self.assertEqual(before_1, (att1.status, att1.leave_type, att1.half_day_status, att1.custom_late_lop_applied, att1.custom_late_grace_used))
        self.assertEqual(before_2, (att2.status, att2.leave_type, att2.half_day_status, att2.custom_late_lop_applied, att2.custom_late_grace_used))

    def test_t12_shift_with_late_entry_marking_disabled_untouched(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:40:00", shift=SHIFT_DISABLED)
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(res, [])
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)

    def test_t13_absent_on_leave_wfh_untouched(self):
        att_abs = self._make_attendance("2026-11-02", in_time_hms=None, out_time_hms=None, working_hours=0.0, status="Absent")
        att_ol = self._make_attendance("2026-11-03", in_time_hms=None, out_time_hms=None, working_hours=0.0, status="On Leave", leave_type="Loss of Pay")
        att_wfh = self._make_attendance("2026-11-04", in_time_hms="09:40:00", status="Work From Home")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(res, [])
        for att, expected_status in ((att_abs, "Absent"), (att_ol, "On Leave"), (att_wfh, "Work From Home")):
            att.reload()
            self.assertEqual(att.status, expected_status)
            self.assertEqual(att.custom_late_lop_applied, 0)
            self.assertEqual(att.custom_late_grace_used, 0)

    def test_t14_rows_outside_cycle_ignored(self):
        att_before = self._make_attendance("2026-10-25", in_time_hms="09:40:00")
        att_after = self._make_attendance("2026-11-26", in_time_hms="09:40:00")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(res, [])
        for att in (att_before, att_after):
            att.reload()
            self.assertEqual(att.status, "Present")
            self.assertEqual(att.custom_late_lop_applied, 0)
            self.assertEqual(att.custom_late_grace_used, 0)
