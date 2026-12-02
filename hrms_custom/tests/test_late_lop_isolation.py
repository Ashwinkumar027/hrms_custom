from unittest.mock import patch
import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import get_datetime

from hrms_custom.hrms_custom.utils.late_lop_engine import evaluate_cycle, get_current_cycle_dates

TEST_COMPANY = "_Test Isolation Company"
TEST_COMPANY_ABBR = "_TIC"
HOLIDAY_LIST_NAME = "_Test Isolation Holiday List"
SHIFT_TYPE_NAME = "_Test Isolation Shift"

EMP_IDS = ["EMP-ISO-001", "EMP-ISO-002", "EMP-ISO-003"]


class TestLateLopIsolation(IntegrationTestCase):
    """FORCED per-employee isolation tests (E3, E4) for CustomShiftType._process."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")

        cls._before_error_logs = set(frappe.get_all("Error Log", pluck="name"))
        cls._before_wapr = set(frappe.get_all("Workflow Action Permitted Role", pluck="name"))
        cls._before_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        cls._before_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))
        cls._deleted_targets = []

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

        if not frappe.db.exists("Shift Type", SHIFT_TYPE_NAME):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": SHIFT_TYPE_NAME,
                "shift_type_name": SHIFT_TYPE_NAME,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "enable_late_entry_marking": 1,
                "late_entry_grace_period": 15,
                "custom_late_entry_grace_days": 0,
                "custom_late_entry_grace_day_time_limit": 30,
                "working_hours_threshold_for_half_day": 8,
                "holiday_list": HOLIDAY_LIST_NAME,
                "enable_auto_attendance": 0,
            }).insert(ignore_permissions=True)

        emps = []
        for idx, emp_id in enumerate(EMP_IDS, start=1):
            existing = frappe.db.get_value("Employee", {"employee_number": emp_id}, "name")
            if existing:
                emp_name = existing
            else:
                emp_doc = frappe.get_doc({
                    "doctype": "Employee",
                    "employee": emp_id,
                    "employee_number": emp_id,
                    "first_name": f"Iso{idx}",
                    "last_name": "Tester",
                    "gender": "Male",
                    "date_of_birth": "1992-01-01",
                    "date_of_joining": "2025-01-01",
                    "company": TEST_COMPANY,
                    "status": "Active",
                    "default_shift": SHIFT_TYPE_NAME,
                    "holiday_list": HOLIDAY_LIST_NAME,
                    "custom_roles_responsibilities": "Test Roles",
                    "ctc": 500000,
                }).insert(ignore_permissions=True, ignore_mandatory=True)
                emp_name = emp_doc.name
            emps.append(emp_name)

            if not frappe.db.exists(
                "Shift Assignment",
                {"employee": emp_name, "shift_type": SHIFT_TYPE_NAME, "docstatus": 1},
            ):
                sa = frappe.get_doc({
                    "doctype": "Shift Assignment",
                    "employee": emp_name,
                    "shift_type": SHIFT_TYPE_NAME,
                    "company": TEST_COMPANY,
                    "start_date": "2026-01-01",
                    "status": "Active",
                })
                sa.insert(ignore_permissions=True)
                sa.submit()

        cls.emp1, cls.emp2, cls.emp3 = sorted(emps)
        frappe.db.commit()

    @classmethod
    def _delete_audit_rows_for_names(cls, names):
        if not names:
            return
        for dt, col in (
            ("Version", "docname"),
            ("Comment", "reference_name"),
            ("Deleted Document", "deleted_name"),
            ("Permission Log", "for_document"),
            ("User Permission", "for_value"),
        ):
            if frappe.db.exists("DocType", dt) and frappe.db.has_column(dt, col):
                for row_name in frappe.get_all(dt, filters={col: ["in", names]}, pluck="name"):
                    if frappe.db.exists(dt, row_name):
                        frappe.delete_doc(dt, row_name, force=True, ignore_permissions=True)

    @classmethod
    def _cleanup_records(cls):
        frappe.set_user("Administrator")
        emps = [getattr(cls, "emp1", None), getattr(cls, "emp2", None), getattr(cls, "emp3", None)]
        emps = [e for e in emps if e]
        if not emps:
            return
        deleted_names = []
        for name in frappe.get_all("Attendance", filters={"employee": ["in", emps]}, pluck="name"):
            doc = frappe.get_doc("Attendance", name)
            if doc.docstatus == 1:
                doc.cancel()
            frappe.delete_doc("Attendance", name, force=True, ignore_permissions=True)
            deleted_names.append(name)
        cls._deleted_targets.extend(deleted_names)
        cls._delete_audit_rows_for_names(deleted_names)
        frappe.db.commit()

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        cls._cleanup_records()
        deleted_targets = list(cls._deleted_targets)
        emps = [e for e in (getattr(cls, "emp1", None), getattr(cls, "emp2", None), getattr(cls, "emp3", None)) if e]

        for sa in frappe.get_all("Shift Assignment", filters={"employee": ["in", emps]}, pluck="name"):
            doc = frappe.get_doc("Shift Assignment", sa)
            if doc.docstatus == 1:
                doc.cancel()
            frappe.delete_doc("Shift Assignment", sa, force=True, ignore_permissions=True)
            deleted_targets.append(sa)

        for emp_name in emps:
            if frappe.db.exists("Employee", emp_name):
                frappe.delete_doc("Employee", emp_name, force=True, ignore_permissions=True)
                deleted_targets.append(emp_name)
            if frappe.db.table_exists("Tracora Employee") and frappe.db.exists("Tracora Employee", emp_name):
                frappe.delete_doc("Tracora Employee", emp_name, force=True, ignore_permissions=True)

        if frappe.db.exists("Shift Type", SHIFT_TYPE_NAME):
            frappe.delete_doc("Shift Type", SHIFT_TYPE_NAME, force=True, ignore_permissions=True)
            deleted_targets.append(SHIFT_TYPE_NAME)

        for hla in frappe.get_all(
            "Holiday List Assignment",
            filters={"applicable_for": "Company", "assigned_to": TEST_COMPANY},
            pluck="name",
        ):
            doc = frappe.get_doc("Holiday List Assignment", hla)
            if doc.docstatus == 1:
                doc.cancel()
            frappe.delete_doc("Holiday List Assignment", hla, force=True, ignore_permissions=True)
            deleted_targets.append(hla)

        if frappe.db.exists("Holiday List", HOLIDAY_LIST_NAME):
            frappe.delete_doc("Holiday List", HOLIDAY_LIST_NAME, force=True, ignore_permissions=True)
            deleted_targets.append(HOLIDAY_LIST_NAME)

        if frappe.db.exists("Company", TEST_COMPANY):
            frappe.delete_doc("Company", TEST_COMPANY, force=True, ignore_permissions=True)
            deleted_targets.append(TEST_COMPANY)

        after_error_logs = set(frappe.get_all("Error Log", pluck="name"))
        for err_name in sorted(after_error_logs - getattr(cls, "_before_error_logs", after_error_logs)):
            if frappe.db.exists("Error Log", err_name):
                frappe.delete_doc("Error Log", err_name, force=True, ignore_permissions=True)
                deleted_targets.append(err_name)

        cls._delete_audit_rows_for_names(list(set(deleted_targets)))

        after_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        for c_name in sorted(after_deleted_comments - getattr(cls, "_before_deleted_comments", after_deleted_comments)):
            if frappe.db.exists("Comment", c_name):
                frappe.delete_doc("Comment", c_name, force=True, ignore_permissions=True)

        after_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))
        for dd_name in sorted(after_deleted_docs - getattr(cls, "_before_deleted_docs", after_deleted_docs)):
            if frappe.db.exists("Deleted Document", dd_name):
                frappe.delete_doc("Deleted Document", dd_name, force=True, ignore_permissions=True)

        after_wapr = set(frappe.get_all("Workflow Action Permitted Role", pluck="name"))
        orphaned_wapr = sorted(after_wapr - getattr(cls, "_before_wapr", after_wapr))
        if orphaned_wapr:
            frappe.db.sql("DELETE FROM `tabWorkflow Action Permitted Role` WHERE name IN %s", (tuple(orphaned_wapr),))

        frappe.db.commit()
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        self._cleanup_records()

    def tearDown(self):
        self._cleanup_records()
        super().tearDown()

    def _make_late_attendance(self, emp, att_date):
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": emp,
            "company": TEST_COMPANY,
            "attendance_date": att_date,
            "status": "Present",
            "shift": SHIFT_TYPE_NAME,
            "in_time": get_datetime(f"{att_date} 09:40:00"),
            "out_time": get_datetime(f"{att_date} 18:30:00"),
            "working_hours": 8.83,
        }).insert(ignore_permissions=True)
        att.submit()
        return att

    def test_E3_FORCED_normal_exception_rolls_back_savepoint_and_continues(self):
        """FORCED: employee 2 writes a row then raises RuntimeError; savepoint rollback undoes emp2 while emp1 & emp3 succeed."""
        cycle_start, _ = get_current_cycle_dates()
        att_date = str(cycle_start)
        att1 = self._make_late_attendance(self.emp1, att_date)
        att2 = self._make_late_attendance(self.emp2, att_date)
        att3 = self._make_late_attendance(self.emp3, att_date)
        frappe.db.commit()

        def fake_evaluate(emp, c_start, c_end, apply=False):
            if emp == self.emp2:
                frappe.db.set_value("Attendance", att2.name, "status", "Half Day", update_modified=True)
                raise RuntimeError("FORCED normal failure on emp2")
            return evaluate_cycle(emp, c_start, c_end, apply=apply)

        shift_doc = frappe.get_doc("Shift Type", SHIFT_TYPE_NAME)
        fake_logs = [{"employee": self.emp1}, {"employee": self.emp2}, {"employee": self.emp3}]

        with (
            patch("hrms.hr.doctype.shift_type.shift_type.ShiftType._process", return_value=None),
            patch("hrms_custom.hrms_custom.utils.late_lop_engine.evaluate_cycle", side_effect=fake_evaluate),
        ):
            shift_doc._process(fake_logs)

        att1.reload()
        att2.reload()
        att3.reload()
        self.assertEqual(att1.status, "Half Day")
        self.assertEqual(att1.custom_late_lop_applied, 1)
        self.assertEqual(att2.status, "Present", f"Expected emp2 partial write rolled back to Present, got {att2.status}")
        self.assertEqual(att3.status, "Half Day")
        self.assertEqual(att3.custom_late_lop_applied, 1)

        err = frappe.get_all(
            "Error Log",
            filters={"method": f"[LateLOPEngine] Auto attendance evaluation failed for {self.emp2}"},
            pluck="name",
        )
        self.assertTrue(err, f"Expected Error Log for {self.emp2}")

    def test_E4_FORCED_deadlock_preserves_committed_emp1_and_continues_emp3(self):
        """FORCED: employee 2 rolls back transaction and raises QueryDeadlockError; committed emp1 survives and emp3 succeeds."""
        cycle_start, _ = get_current_cycle_dates()
        att_date = str(cycle_start)
        att1 = self._make_late_attendance(self.emp1, att_date)
        att2 = self._make_late_attendance(self.emp2, att_date)
        att3 = self._make_late_attendance(self.emp3, att_date)
        frappe.db.commit()

        def fake_evaluate(emp, c_start, c_end, apply=False):
            if emp == self.emp2:
                frappe.db.set_value("Attendance", att2.name, "status", "Half Day", update_modified=True)
                frappe.db.rollback()
                raise frappe.QueryDeadlockError((1213, "FORCED deadlock on emp2"))
            return evaluate_cycle(emp, c_start, c_end, apply=apply)

        shift_doc = frappe.get_doc("Shift Type", SHIFT_TYPE_NAME)
        fake_logs = [{"employee": self.emp1}, {"employee": self.emp2}, {"employee": self.emp3}]

        with (
            patch("hrms.hr.doctype.shift_type.shift_type.ShiftType._process", return_value=None),
            patch("hrms_custom.hrms_custom.utils.late_lop_engine.evaluate_cycle", side_effect=fake_evaluate),
        ):
            shift_doc._process(fake_logs)

        att1.reload()
        att2.reload()
        att3.reload()
        self.assertEqual(att1.status, "Half Day", f"Expected committed emp1 Half Day to survive emp2 deadlock rollback, got {att1.status}")
        self.assertEqual(att1.custom_late_lop_applied, 1)
        self.assertEqual(att2.status, "Present")
        self.assertEqual(att3.status, "Half Day")
        self.assertEqual(att3.custom_late_lop_applied, 1)

        err = frappe.get_all(
            "Error Log",
            filters={"method": f"[LateLOPEngine] Auto attendance evaluation failed for {self.emp2}"},
            pluck="name",
        )
        self.assertTrue(err, f"Expected Error Log for {self.emp2}")

    def test_E5_FORCED_last_employee_normal_exception_commits_error_log_and_rolls_back_partial_write(self):
        """FORCED: last employee (emp3) writes a row then raises RuntimeError; after test rollback(), Error Log survives, emp3 is rolled back, emp1 & emp2 persist."""
        cycle_start, _ = get_current_cycle_dates()
        att_date = str(cycle_start)
        att1 = self._make_late_attendance(self.emp1, att_date)
        att2 = self._make_late_attendance(self.emp2, att_date)
        att3 = self._make_late_attendance(self.emp3, att_date)
        frappe.db.commit()

        def fake_evaluate(emp, c_start, c_end, apply=False):
            if emp == self.emp3:
                frappe.db.set_value("Attendance", att3.name, "status", "Half Day", update_modified=True)
                raise RuntimeError("FORCED normal failure on last emp3")
            return evaluate_cycle(emp, c_start, c_end, apply=apply)

        shift_doc = frappe.get_doc("Shift Type", SHIFT_TYPE_NAME)
        fake_logs = [{"employee": self.emp1}, {"employee": self.emp2}, {"employee": self.emp3}]

        with (
            patch("hrms.hr.doctype.shift_type.shift_type.ShiftType._process", return_value=None),
            patch("hrms_custom.hrms_custom.utils.late_lop_engine.evaluate_cycle", side_effect=fake_evaluate),
        ):
            shift_doc._process(fake_logs)

        frappe.db.rollback()

        err = frappe.get_all(
            "Error Log",
            filters={"method": f"[LateLOPEngine] Auto attendance evaluation failed for {self.emp3}"},
            pluck="name",
        )
        self.assertTrue(err, f"Expected committed Error Log for last employee {self.emp3} after rollback()")

        att1.reload()
        att2.reload()
        att3.reload()
        self.assertEqual(att3.status, "Present", f"Expected emp3 partial write rolled back to Present, got {att3.status}")
        self.assertEqual(att1.status, "Half Day")
        self.assertEqual(att2.status, "Half Day")

    def test_E6_FORCED_last_employee_deadlock_commits_error_log_and_preserves_earlier_employees(self):
        """FORCED: last employee (emp3) rolls back and raises QueryDeadlockError; after test rollback(), Error Log survives and emp1 & emp2 persist."""
        cycle_start, _ = get_current_cycle_dates()
        att_date = str(cycle_start)
        att1 = self._make_late_attendance(self.emp1, att_date)
        att2 = self._make_late_attendance(self.emp2, att_date)
        att3 = self._make_late_attendance(self.emp3, att_date)
        frappe.db.commit()

        def fake_evaluate(emp, c_start, c_end, apply=False):
            if emp == self.emp3:
                frappe.db.set_value("Attendance", att3.name, "status", "Half Day", update_modified=True)
                frappe.db.rollback()
                raise frappe.QueryDeadlockError((1213, "FORCED deadlock on last emp3"))
            return evaluate_cycle(emp, c_start, c_end, apply=apply)

        shift_doc = frappe.get_doc("Shift Type", SHIFT_TYPE_NAME)
        fake_logs = [{"employee": self.emp1}, {"employee": self.emp2}, {"employee": self.emp3}]

        with (
            patch("hrms.hr.doctype.shift_type.shift_type.ShiftType._process", return_value=None),
            patch("hrms_custom.hrms_custom.utils.late_lop_engine.evaluate_cycle", side_effect=fake_evaluate),
        ):
            shift_doc._process(fake_logs)

        frappe.db.rollback()

        err = frappe.get_all(
            "Error Log",
            filters={"method": f"[LateLOPEngine] Auto attendance evaluation failed for {self.emp3}"},
            pluck="name",
        )
        self.assertTrue(err, f"Expected committed Error Log for last employee {self.emp3} after rollback()")

        att1.reload()
        att2.reload()
        self.assertEqual(att1.status, "Half Day")
        self.assertEqual(att2.status, "Half Day")
