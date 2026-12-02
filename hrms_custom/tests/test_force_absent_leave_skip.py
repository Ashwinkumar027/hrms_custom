from datetime import datetime, timedelta
import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import nowdate, add_to_date, get_datetime

from hrms_custom.hrms_custom.utils.attendance_request_guard import FULL_DAY_REASONS
import hrms_custom.hrms_custom.utils.force_absent_missing_checkout as force_absent_missing_checkout

TEST_COMPANY = "_Test Limit Company"
EMP_LEAVE_USER = "test_g3_leave_emp@example.com"


class TestForceAbsentLeaveSkip(IntegrationTestCase):
    """
    Unit/Integration tests for Issue 6: force_absent_missing_checkout skipping rows
    covered by an approved Leave Application.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")

        if not frappe.db.exists("Company", TEST_COMPANY):
            frappe.get_doc({
                "doctype": "Company",
                "company_name": TEST_COMPANY,
                "abbr": "_TLC2",
                "default_currency": "INR",
                "country": "India",
            }).insert(ignore_permissions=True)

        cls._before_wapr = set(frappe.get_all("Workflow Action Permitted Role", pluck="name"))
        cls._created_email_queues = []
        if not frappe.db.exists("User", EMP_LEAVE_USER):
            before_eq = set(frappe.get_all("Email Queue", pluck="name"))
            u = frappe.get_doc({
                "doctype": "User",
                "email": EMP_LEAVE_USER,
                "first_name": "LeaveEmp",
                "enabled": 1,
                "user_type": "System User",
            })
            u.insert(ignore_permissions=True)
            u.add_roles("Employee", "Employee Self Service")
            after_eq = set(frappe.get_all("Email Queue", pluck="name"))
            cls._created_email_queues.extend(sorted(after_eq - before_eq))

        cls.emp_leave = cls._create_employee("EMP-G3-LEAVE-001", "Leave", "Employee", EMP_LEAVE_USER)
        frappe.db.commit()

    @classmethod
    def _create_employee(cls, emp_id, first_name, last_name, user_id):
        existing = frappe.db.get_value("Employee", {"user_id": user_id}, "name")
        if existing:
            return existing
        emp = frappe.get_doc({
            "doctype": "Employee",
            "employee": emp_id,
            "first_name": first_name,
            "last_name": last_name,
            "company": TEST_COMPANY,
            "status": "Active",
            "date_of_joining": "2026-01-01",
            "date_of_birth": "1990-01-01",
            "gender": "Female",
            "employee_number": emp_id,
            "custom_roles_responsibilities": "Test Roles",
            "ctc": 500000,
            "user_id": user_id,
        }).insert(ignore_permissions=True, ignore_mandatory=True)
        return emp.name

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
            ("PWA Notification", "reference_document_name"),
        ):
            if frappe.db.exists("DocType", dt) and frappe.db.has_column(dt, col):
                for row_name in frappe.get_all(dt, filters={col: ["in", names]}, pluck="name"):
                    frappe.delete_doc(dt, row_name, force=True, ignore_permissions=True)

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        before_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        before_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))

        cls._cleanup_all()

        deleted_targets = []
        up_names = []
        if getattr(cls, "emp_leave", None):
            up_names.extend(frappe.get_all("User Permission", filters={"for_value": cls.emp_leave}, pluck="name"))
        up_names.extend(frappe.get_all("User Permission", filters={"user": EMP_LEAVE_USER}, pluck="name"))
        up_names = list(set(up_names))
        if getattr(cls, "emp_leave", None) and frappe.db.exists("Employee", cls.emp_leave):
            frappe.delete_doc("Employee", cls.emp_leave, force=True, ignore_permissions=True)
            deleted_targets.append(cls.emp_leave)
        if frappe.db.exists("User", EMP_LEAVE_USER):
            frappe.delete_doc("User", EMP_LEAVE_USER, force=True, ignore_permissions=True)
            deleted_targets.append(EMP_LEAVE_USER)
        if getattr(cls, "emp_leave", None) and frappe.db.table_exists("Tracora Employee") and frappe.db.exists("Tracora Employee", cls.emp_leave):
            frappe.delete_doc("Tracora Employee", cls.emp_leave, force=True, ignore_permissions=True)
        for eq_name in getattr(cls, "_created_email_queues", []):
            if frappe.db.exists("Email Queue", eq_name):
                frappe.delete_doc("Email Queue", eq_name, force=True, ignore_permissions=True)
                deleted_targets.append(eq_name)

        cls._delete_audit_rows_for_names(deleted_targets + up_names)

        after_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        for c_name in sorted(after_deleted_comments - before_deleted_comments):
            if frappe.db.exists("Comment", c_name):
                frappe.delete_doc("Comment", c_name, force=True, ignore_permissions=True)

        after_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))
        for dd_name in sorted(after_deleted_docs - before_deleted_docs):
            if frappe.db.exists("Deleted Document", dd_name):
                frappe.delete_doc("Deleted Document", dd_name, force=True, ignore_permissions=True)

        after_wapr = set(frappe.get_all("Workflow Action Permitted Role", pluck="name"))
        orphaned_wapr = sorted(after_wapr - getattr(cls, "_before_wapr", after_wapr))
        if orphaned_wapr:
            frappe.db.sql("DELETE FROM `tabWorkflow Action Permitted Role` WHERE name IN %s", (tuple(orphaned_wapr),))

        frappe.db.commit()
        super().tearDownClass()

    @classmethod
    def _cleanup_all(cls):
        if not hasattr(cls, "emp_leave") or not cls.emp_leave:
            return
        before_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        before_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))

        ar_names = frappe.get_all("Attendance Request", filters={"employee": cls.emp_leave}, pluck="name")
        att_names = frappe.get_all("Attendance", filters={"employee": cls.emp_leave}, pluck="name")
        chk_names = frappe.get_all("Employee Checkin", filters={"employee": cls.emp_leave}, pluck="name")
        la_names = frappe.get_all("Leave Application", filters={"employee": cls.emp_leave}, pluck="name")

        for name in ar_names:
            wa_names = frappe.get_all(
                "Workflow Action",
                filters={"reference_doctype": "Attendance Request", "reference_name": name},
                pluck="name",
            )
            if wa_names:
                frappe.db.sql("DELETE FROM `tabWorkflow Action Permitted Role` WHERE parent IN %s", (wa_names,))
            for wa_name in wa_names:
                frappe.delete_doc("Workflow Action", wa_name, force=True, ignore_permissions=True)

        for name in chk_names:
            frappe.db.set_value("Employee Checkin", name, "attendance", None, update_modified=False)
        for name in att_names:
            frappe.db.set_value(
                "Attendance",
                name,
                {"attendance_request": None, "custom_attendance_request": None, "leave_application": None},
                update_modified=False,
            )

        for dt, names in (
            ("Attendance Request", ar_names),
            ("Attendance", att_names),
            ("Employee Checkin", chk_names),
            ("Leave Application", la_names),
        ):
            for name in names:
                if frappe.db.exists(dt, name):
                    doc = frappe.get_doc(dt, name)
                    if getattr(doc, "docstatus", 0) == 1:
                        doc.flags.ignore_permissions = True
                        try:
                            doc.cancel()
                        except Exception:
                            frappe.db.set_value(dt, name, "docstatus", 2, update_modified=False)
                    frappe.delete_doc(dt, name, force=True, ignore_permissions=True)

        all_names = ar_names + att_names + chk_names + la_names
        cls._delete_audit_rows_for_names(all_names)

        after_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        for c_name in sorted(after_deleted_comments - before_deleted_comments):
            if frappe.db.exists("Comment", c_name):
                frappe.delete_doc("Comment", c_name, force=True, ignore_permissions=True)

        after_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))
        for dd_name in sorted(after_deleted_docs - before_deleted_docs):
            if frappe.db.exists("Deleted Document", dd_name):
                frappe.delete_doc("Deleted Document", dd_name, force=True, ignore_permissions=True)

        after_wapr = set(frappe.get_all("Workflow Action Permitted Role", pluck="name"))
        orphaned_wapr = sorted(after_wapr - getattr(cls, "_before_wapr", after_wapr))
        if orphaned_wapr:
            frappe.db.sql("DELETE FROM `tabWorkflow Action Permitted Role` WHERE name IN %s", (tuple(orphaned_wapr),))

        frappe.db.commit()

    def setUp(self):
        frappe.set_user("Administrator")
        self._cleanup_all()

    def tearDown(self):
        frappe.set_user("Administrator")
        self._cleanup_all()

    def _create_leave_application(self, from_date, to_date, status="Approved", docstatus=1):
        la = frappe.new_doc("Leave Application")
        la.employee = self.emp_leave
        la.leave_type = "Casual Leave"
        la.from_date = from_date
        la.to_date = to_date
        la.company = TEST_COMPANY
        la.flags.ignore_permissions = True
        la.flags.ignore_validate = True
        la.flags.ignore_mandatory = True
        la.insert()
        frappe.db.set_value(
            "Leave Application",
            la.name,
            {"docstatus": docstatus, "status": status},
            update_modified=False,
        )
        la.reload()
        return la

    def _create_attendance_with_autoclosed_out(self, attendance_date, leave_application=None):
        att = frappe.new_doc("Attendance")
        att.employee = self.emp_leave
        att.attendance_date = attendance_date
        att.status = "Present"
        att.company = TEST_COMPANY
        if leave_application:
            att.leave_application = leave_application
        att.flags.ignore_permissions = True
        att.flags.ignore_validate = True
        att.insert()
        att.submit()

        # create auto-closed OUT checkin linked to this attendance
        ck = frappe.new_doc("Employee Checkin")
        ck.employee = self.emp_leave
        ck.time = get_datetime(f"{attendance_date} 19:00:00")
        ck.log_type = "OUT"
        ck.attendance = att.name
        ck.custom_auto_closed = 1
        ck.flags.ignore_permissions = True
        ck.flags.ignore_validate = True
        ck.insert()

        return att

    def test_row_with_leave_application_and_dates_covered_by_approved_leave_is_skipped(self):
        att_date = add_to_date(nowdate(), days=-2)
        la = self._create_leave_application(from_date=att_date, to_date=att_date, status="Approved", docstatus=1)
        att = self._create_attendance_with_autoclosed_out(att_date, leave_application=la.name)

        force_absent_missing_checkout.execute()
        att.reload()

        self.assertEqual(att.status, "Present")
        self.assertNotEqual(att.custom_absent_due_to_missing_checkout, 1)

    def test_row_with_leave_application_but_leave_not_approved_is_not_skipped(self):
        att_date_1 = add_to_date(nowdate(), days=-2)
        la_rej = self._create_leave_application(from_date=att_date_1, to_date=att_date_1, status="Rejected", docstatus=1)
        att1 = self._create_attendance_with_autoclosed_out(att_date_1, leave_application=la_rej.name)

        att_date_2 = add_to_date(nowdate(), days=-3)
        la_open = self._create_leave_application(from_date=att_date_2, to_date=att_date_2, status="Open", docstatus=0)
        att2 = self._create_attendance_with_autoclosed_out(att_date_2, leave_application=la_open.name)

        force_absent_missing_checkout.execute()
        att1.reload()
        att2.reload()

        self.assertEqual(att1.status, "Half Day")
        self.assertEqual(att1.half_day_status, "Absent")
        self.assertEqual(att1.leave_type, "Loss of Pay")
        self.assertEqual(att1.custom_absent_due_to_missing_checkout, 1)
        self.assertEqual(att2.status, "Half Day")
        self.assertEqual(att2.half_day_status, "Absent")
        self.assertEqual(att2.leave_type, "Loss of Pay")
        self.assertEqual(att2.custom_absent_due_to_missing_checkout, 1)

    def test_row_with_leave_application_but_dates_not_covered_is_not_skipped(self):
        att_date = add_to_date(nowdate(), days=-2)
        # Approved Leave Application for a different date range
        la = self._create_leave_application(
            from_date=add_to_date(nowdate(), days=-10),
            to_date=add_to_date(nowdate(), days=-5),
            status="Approved",
            docstatus=1,
        )
        att = self._create_attendance_with_autoclosed_out(att_date, leave_application=la.name)

        force_absent_missing_checkout.execute()
        att.reload()

        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertEqual(att.leave_type, "Loss of Pay")
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)

    def test_row_without_leave_application_is_processed_as_before(self):
        att_date = add_to_date(nowdate(), days=-2)
        att = self._create_attendance_with_autoclosed_out(att_date, leave_application=None)

        force_absent_missing_checkout.execute()
        att.reload()

        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertEqual(att.leave_type, "Loss of Pay")
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)

    def test_row_covered_by_unlinked_approved_full_day_request_is_skipped(self):
        att_date = add_to_date(nowdate(), days=-2)
        att = self._create_attendance_with_autoclosed_out(att_date, leave_application=None)
        ar = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp_leave,
            "company": TEST_COMPANY,
            "from_date": att_date,
            "to_date": att_date,
            "reason": "Work From Home",
            "explanation": "Unlinked WFH request",
        })
        ar.flags.ignore_permissions = True
        ar.flags.ignore_validate = True
        ar.insert()
        frappe.db.set_value("Attendance Request", ar.name, "docstatus", 1, update_modified=False)

        force_absent_missing_checkout.execute()
        att.reload()

        self.assertEqual(att.status, "Present")
        self.assertNotEqual(att.custom_absent_due_to_missing_checkout, 1)

    def test_row_covered_by_permission_request_is_not_skipped(self):
        att_date = add_to_date(nowdate(), days=-2)
        att = self._create_attendance_with_autoclosed_out(att_date, leave_application=None)
        ar = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp_leave,
            "company": TEST_COMPANY,
            "from_date": att_date,
            "to_date": att_date,
            "reason": "Late In",
            "explanation": "Short permission does not excuse missing checkout",
        })
        ar.flags.ignore_permissions = True
        ar.flags.ignore_validate = True
        ar.insert()
        frappe.db.set_value("Attendance Request", ar.name, "docstatus", 1, update_modified=False)

        force_absent_missing_checkout.execute()
        att.reload()

        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertEqual(att.leave_type, "Loss of Pay")
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)

    def test_full_day_reasons_unchanged(self):
        expected = {"Regularization", "On Duty", "Work From Home"}
        self.assertEqual(set(FULL_DAY_REASONS), expected)
        self.assertNotIn("Permission", FULL_DAY_REASONS)
        self.assertNotIn("Late In", FULL_DAY_REASONS)
        self.assertNotIn("Early Out", FULL_DAY_REASONS)
        self.assertNotIn("Week Off Credit", FULL_DAY_REASONS)

    def test_candidates_processed_in_deterministic_ascending_order(self):
        # Insert later date first, earlier date second; default modified desc would process earlier first,
        # so insert earlier date first and later date second -> default modified desc processes later first!
        att_earlier = self._create_attendance_with_autoclosed_out(add_to_date(nowdate(), days=-4))
        att_later = self._create_attendance_with_autoclosed_out(add_to_date(nowdate(), days=-2))

        seen_order = []
        orig_force = force_absent_missing_checkout._force_absent

        def spy_force(att):
            seen_order.append(att.name)
            return orig_force(att)

        from unittest.mock import patch
        with patch.object(force_absent_missing_checkout, "_force_absent", side_effect=spy_force):
            force_absent_missing_checkout.execute()

        self.assertIn(att_earlier.name, seen_order)
        self.assertIn(att_later.name, seen_order)
        self.assertLess(seen_order.index(att_earlier.name), seen_order.index(att_later.name))

    def test_deadlock_on_for_update_is_retried_and_succeeds(self):
        # FORCED: simulates MySQL 1213 deadlock on first FOR UPDATE call via mock.
        import MySQLdb
        from unittest.mock import patch

        att = self._create_attendance_with_autoclosed_out(add_to_date(nowdate(), days=-2))
        frappe.db.commit()
        orig_sql = frappe.db.sql
        calls = {"count": 0}

        def flaky_sql(query, *args, **kwargs):
            if "FOR UPDATE" in str(query) and calls["count"] == 0:
                calls["count"] += 1
                raise MySQLdb.OperationalError(1213, "Deadlock found when trying to get lock; try restarting transaction")
            return orig_sql(query, *args, **kwargs)

        with patch.object(frappe.db, "sql", side_effect=flaky_sql):
            force_absent_missing_checkout.execute()

        att.reload()
        self.assertEqual(calls["count"], 1)
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)

    def test_force_absent_updates_modified_timestamp(self):
        att_date = add_to_date(nowdate(), days=-2)
        att = self._create_attendance_with_autoclosed_out(att_date, leave_application=None)
        # FORCED: backdate modified to 2026-01-01 00:00:00 to verify execute() updates modified.
        frappe.db.set_value("Attendance", att.name, "modified", "2026-01-01 00:00:00", update_modified=False)

        force_absent_missing_checkout.execute()
        att.reload()

        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertEqual(att.leave_type, "Loss of Pay")
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)
        self.assertEqual(att.custom_absent_reason, force_absent_missing_checkout.ABSENT_REASON)
        self.assertEqual(att.late_entry, 0)
        self.assertEqual(att.early_exit, 0)
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)
        self.assertGreater(
            str(att.modified),
            "2026-01-01 00:00:00",
            f"Expected modified > 2026-01-01 00:00:00, got {att.modified}",
        )
