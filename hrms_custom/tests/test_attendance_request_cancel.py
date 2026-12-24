from unittest.mock import patch
import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

TEST_COMPANY = "_Test RegCancel Company"
TEST_COMPANY_ABBR = "_TRCC"
HOLIDAY_LIST_NAME = "_Test RegCancel Holiday List"
SHIFT_TYPE_NAME = "_Test RegCancel Shift"
LEAVE_TYPE_NAME = "_Test RegCancel Leave Type"
EMP_ID = "EMP-REGCANCEL-001"


class TestAttendanceRequestCancel(IntegrationTestCase):
    """Integration tests for CustomAttendanceRequest.on_cancel() / _smart_cancel_attendance()."""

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
        cls._suite_start_time = frappe.utils.now_datetime()
        frappe.set_user("Administrator")

        cls._before_wapr = set(frappe.get_all("Workflow Action Permitted Role", pluck="name"))
        cls._before_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        cls._before_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))
        cls._before_pwa = set(frappe.get_all("PWA Notification", pluck="name"))
        cls._before_wa = set(frappe.get_all("Workflow Action", pluck="name"))
        cls._deleted_targets = []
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
                    "holiday_list": HOLIDAY_LIST_NAME,
                    "enable_auto_attendance": 0,
                    "enable_late_entry_marking": 1,
                    "late_entry_grace_period": 15,
                    "working_hours_threshold_for_half_day": 4.0,
                }
            ).insert(ignore_permissions=True)

        existing_emp = frappe.db.get_value("Employee", {"employee_number": EMP_ID}, "name")
        if not existing_emp:
            emp = frappe.get_doc(
                {
                    "doctype": "Employee",
                    "employee": EMP_ID,
                    "employee_number": EMP_ID,
                    "first_name": "RegCancel",
                    "last_name": "Employee",
                    "gender": "Male",
                    "date_of_birth": "1992-01-01",
                    "date_of_joining": "2025-01-01",
                    "company": TEST_COMPANY,
                    "status": "Active",
                    "default_shift": SHIFT_TYPE_NAME,
                    "custom_roles_responsibilities": "Test Roles",
                    "ctc": 500000,
                }
            )
            emp.insert(ignore_permissions=True)
            cls.emp = emp.name
        else:
            cls.emp = existing_emp

        if not frappe.db.exists(
            "Shift Assignment",
            {"employee": cls.emp, "shift_type": SHIFT_TYPE_NAME, "docstatus": 1},
        ):
            sa = frappe.get_doc(
                {
                    "doctype": "Shift Assignment",
                    "employee": cls.emp,
                    "shift_type": SHIFT_TYPE_NAME,
                    "company": TEST_COMPANY,
                    "start_date": "2026-01-01",
                    "status": "Active",
                }
            )
            sa.insert(ignore_permissions=True)
            sa.submit()

        for rt, behavior in [
            ("Work From Home Allowance", "Creates Attendance"),
            ("Permission", "Tags Existing Attendance"),
            ("Missed Attendance", "Creates Attendance"),
            ("On Duty", "Creates Attendance"),
        ]:
            if not frappe.db.exists("Attendance Reason Type", rt):
                frappe.get_doc(
                    {
                        "doctype": "Attendance Reason Type",
                        "name": rt,
                        "type_name": rt,
                        "attendance_behavior": behavior,
                        "is_active": 1,
                    }
                ).insert(ignore_permissions=True)
                cls._created_reason_types.append(rt)

        for r_name, rt in [
            ("Work From Home", "Work From Home Allowance"),
            ("Late In", "Permission"),
            ("Regularization", "Missed Attendance"),
            ("On Duty", "On Duty"),
        ]:
            if not frappe.db.exists("Attendance Reason", r_name):
                frappe.get_doc(
                    {
                        "doctype": "Attendance Reason",
                        "name": r_name,
                        "reason_name": r_name,
                        "attendance_reason_type": rt,
                        "is_active": 1,
                    }
                ).insert(ignore_permissions=True)
                cls._created_reasons.append(r_name)

        frappe.db.delete("Attendance Reason Allocation", {"company": TEST_COMPANY})
        for rt in ["Work From Home Allowance", "Permission", "Missed Attendance", "On Duty"]:
            alloc = frappe.get_doc(
                {
                    "doctype": "Attendance Reason Allocation",
                    "applies_to": "Company",
                    "company": TEST_COMPANY,
                    "attendance_reason_type": rt,
                    "effective_from": "2026-01-01",
                    "monthly_limit": 20,
                    "period_start_day": 1,
                }
            )
            alloc.insert(ignore_permissions=True)
            alloc.submit()

        if not frappe.db.exists("Leave Type", LEAVE_TYPE_NAME):
            frappe.get_doc(
                {
                    "doctype": "Leave Type",
                    "leave_type_name": LEAVE_TYPE_NAME,
                    "is_lwp": 1,
                    "allow_negative": 1,
                }
            ).insert(ignore_permissions=True)

        frappe.clear_cache()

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
            ("Workflow Action", "reference_name"),
        ):
            if frappe.db.exists("DocType", dt) and frappe.db.has_column(dt, col):
                for row_name in frappe.get_all(dt, filters={col: ["in", names]}, pluck="name"):
                    if frappe.db.exists(dt, row_name):
                        frappe.delete_doc(dt, row_name, force=True, ignore_permissions=True)

    @classmethod
    def _cleanup_emp_records(cls):
        frappe.set_user("Administrator")
        deleted_names = []
        for name in frappe.get_all(
            "Attendance Request", filters={"company": TEST_COMPANY}, pluck="name"
        ):
            doc = frappe.get_doc("Attendance Request", name)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
            deleted_names.append(name)

        for name in frappe.get_all(
            "Attendance", filters={"employee": cls.emp}, pluck="name"
        ):
            doc = frappe.get_doc("Attendance", name)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
            deleted_names.append(name)

        for name in frappe.get_all(
            "Leave Application", filters={"employee": cls.emp}, pluck="name"
        ):
            doc = frappe.get_doc("Leave Application", name)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
            deleted_names.append(name)

        for name in frappe.get_all(
            "Employee Checkin", filters={"employee": cls.emp}, pluck="name"
        ):
            frappe.delete_doc("Employee Checkin", name, force=True, ignore_permissions=True)
            deleted_names.append(name)

        cls._deleted_targets.extend(deleted_names)
        cls._delete_audit_rows_for_names(deleted_names)

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        cls._cleanup_emp_records()

        deleted_targets = list(cls._deleted_targets)

        for name in frappe.get_all(
            "Attendance Reason Allocation", filters={"company": TEST_COMPANY}, pluck="name"
        ):
            doc = frappe.get_doc("Attendance Reason Allocation", name)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
            deleted_targets.append(name)

        for name in frappe.get_all(
            "Holiday List Assignment", filters={"assigned_to": TEST_COMPANY}, pluck="name"
        ):
            doc = frappe.get_doc("Holiday List Assignment", name)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
            deleted_targets.append(name)

        for name in frappe.get_all(
            "Shift Assignment", filters={"employee": cls.emp}, pluck="name"
        ):
            doc = frappe.get_doc("Shift Assignment", name)
            if doc.docstatus == 1:
                doc.cancel()
            doc.delete(force=True)
            deleted_targets.append(name)

        for r_name in cls._created_reasons:
            if frappe.db.exists("Attendance Reason", r_name):
                frappe.delete_doc("Attendance Reason", r_name, force=True, ignore_permissions=True)
                deleted_targets.append(r_name)

        for rt in cls._created_reason_types:
            if frappe.db.exists("Attendance Reason Type", rt):
                frappe.delete_doc("Attendance Reason Type", rt, force=True, ignore_permissions=True)
                deleted_targets.append(rt)

        if frappe.db.exists("Leave Type", LEAVE_TYPE_NAME):
            frappe.delete_doc("Leave Type", LEAVE_TYPE_NAME, force=True, ignore_permissions=True)
            deleted_targets.append(LEAVE_TYPE_NAME)

        if getattr(cls, "emp", None) and frappe.db.exists("Employee", cls.emp):
            frappe.delete_doc("Employee", cls.emp, force=True, ignore_permissions=True)
            deleted_targets.append(cls.emp)

        if getattr(cls, "emp", None) and frappe.db.table_exists("Tracora Employee") and frappe.db.exists("Tracora Employee", cls.emp):
            frappe.delete_doc("Tracora Employee", cls.emp, force=True, ignore_permissions=True)

        if frappe.db.exists("Shift Type", SHIFT_TYPE_NAME):
            frappe.delete_doc("Shift Type", SHIFT_TYPE_NAME, force=True, ignore_permissions=True)
            deleted_targets.append(SHIFT_TYPE_NAME)

        if frappe.db.exists("Holiday List", HOLIDAY_LIST_NAME):
            frappe.delete_doc("Holiday List", HOLIDAY_LIST_NAME, force=True, ignore_permissions=True)
            deleted_targets.append(HOLIDAY_LIST_NAME)

        if frappe.db.exists("Company", TEST_COMPANY):
            frappe.delete_doc("Company", TEST_COMPANY, force=True, ignore_permissions=True)
            deleted_targets.append(TEST_COMPANY)

        cls._delete_audit_rows_for_names(list(set(deleted_targets)))

        after_pwa = set(frappe.get_all("PWA Notification", pluck="name"))
        for pwa_name in sorted(after_pwa - getattr(cls, "_before_pwa", after_pwa)):
            if frappe.db.exists("PWA Notification", pwa_name):
                frappe.delete_doc("PWA Notification", pwa_name, force=True, ignore_permissions=True)

        after_wa = set(frappe.get_all("Workflow Action", pluck="name"))
        for wa_name in sorted(after_wa - getattr(cls, "_before_wa", after_wa)):
            if frappe.db.exists("Workflow Action", wa_name):
                frappe.delete_doc("Workflow Action", wa_name, force=True, ignore_permissions=True)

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
        self._cleanup_emp_records()

    def tearDown(self):
        self._cleanup_emp_records()
        super().tearDown()

    def _d(self, days_ago):
        return add_days(getdate(nowdate()), -days_ago)

    def _make_attendance(
        self,
        att_date,
        status,
        half_day_status=None,
        missing_checkout=0,
    ):
        doc = frappe.get_doc(
            {
                "doctype": "Attendance",
                "employee": self.emp,
                "attendance_date": att_date,
                "company": TEST_COMPANY,
                "shift": SHIFT_TYPE_NAME,
                "status": status,
                "half_day_status": half_day_status,
                "custom_absent_due_to_missing_checkout": missing_checkout,
            }
        )
        doc.insert(ignore_permissions=True)
        doc.submit()
        return doc

    def _make_and_submit_ar(self, reason, from_date, to_date=None, ignore_validate=False):
        data = {
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "shift": SHIFT_TYPE_NAME,
            "reason": reason,
            "from_date": from_date,
            "to_date": to_date or from_date,
            "explanation": f"Test {reason}",
        }
        if reason in ("Regularization", "On Duty"):
            data["custom_from_time"] = "09:00:00"
            data["custom_to_time"] = "18:00:00"
        ar = frappe.get_doc(data)
        if ignore_validate:
            ar.flags.ignore_validate = True
        ar.insert(ignore_permissions=True)
        if ignore_validate:
            ar.flags.ignore_validate = True
        ar.submit()
        return ar

    def test_t1_regularization_half_day_cancel_restores_half_day(self):
        """T1: Half Day (half_day_status=Absent, no missing-checkout flag) -> Present -> cancel -> Half Day."""
        d = self._d(1)
        att = self._make_attendance(d, "Half Day", half_day_status="Absent", missing_checkout=0)

        ar = self._make_and_submit_ar("Regularization", d)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_attendance_request, ar.name)

        ar.cancel()
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertIsNone(att.custom_attendance_request)

    def test_t2_regularization_half_day_missing_checkout_cancel_restores_half_day_lop(self):
        """T2: Half Day with custom_absent_due_to_missing_checkout=1 -> Present -> cancel -> Half Day + Loss of Pay."""
        d = self._d(1)
        att = self._make_attendance(d, "Half Day", half_day_status="Absent", missing_checkout=1)
        initial_reason = att.custom_absent_reason

        ar = self._make_and_submit_ar("Regularization", d)
        att.reload()
        self.assertEqual(att.status, "Present")

        ar.cancel()
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertEqual(att.leave_type, "Loss of Pay")
        self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)
        self.assertEqual(att.custom_absent_reason, initial_reason)
        self.assertIsNone(att.custom_attendance_request)
        self.assertIsNone(att.attendance_request)

    def test_t3_linked_row_with_leave_application_keeps_status_clears_link(self):
        """T3 (forced-state test): Linked row with leave_application keeps status and clears custom_attendance_request."""
        d = self._d(1)
        la = frappe.get_doc(
            {
                "doctype": "Leave Application",
                "employee": self.emp,
                "company": TEST_COMPANY,
                "leave_type": LEAVE_TYPE_NAME,
                "leave_approver": "Administrator",
                "from_date": d,
                "to_date": d,
                "status": "Approved",
            }
        )
        la.insert(ignore_permissions=True)
        la.submit()

        att_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": d, "docstatus": 1},
            "name",
        )
        self.assertTrue(att_name)

        ar = self._make_and_submit_ar("Regularization", d, ignore_validate=True)
        frappe.db.set_value("Attendance", att_name, "custom_attendance_request", ar.name)

        ar.cancel()
        att = frappe.get_doc("Attendance", att_name)
        self.assertEqual(att.status, "On Leave")
        self.assertEqual(att.leave_application, la.name)
        self.assertIsNone(att.custom_attendance_request)

    def test_t3c_linked_present_row_with_leave_application_keeps_status_clears_link(self):
        """T3c (forced-state test): Present row linked to AR and having leave_application keeps Present and clears link."""
        d1 = self._d(2)
        d2 = self._d(1)
        la = frappe.get_doc(
            {
                "doctype": "Leave Application",
                "employee": self.emp,
                "company": TEST_COMPANY,
                "leave_type": LEAVE_TYPE_NAME,
                "leave_approver": "Administrator",
                "from_date": d1,
                "to_date": d1,
                "status": "Approved",
            }
        )
        la.insert(ignore_permissions=True)
        la.submit()

        att = self._make_attendance(d2, "Absent", half_day_status=None, missing_checkout=0)
        ar = self._make_and_submit_ar("Regularization", d2)
        frappe.db.set_value("Attendance", att.name, "leave_application", la.name)

        ar.cancel()
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.leave_application, la.name)
        self.assertIsNone(att.custom_attendance_request)

    def test_t4_plain_absent_no_half_day_status_cancel_gives_absent(self):
        """T4: Plain Absent row with no half_day_status -> Present -> cancel -> Absent."""
        d = self._d(1)
        att = self._make_attendance(d, "Absent", half_day_status=None, missing_checkout=0)

        ar = self._make_and_submit_ar("Regularization", d)
        att.reload()
        self.assertEqual(att.status, "Present")

        ar.cancel()
        att.reload()
        self.assertEqual(att.status, "Absent")
        self.assertIsNone(att.half_day_status)
        self.assertIsNone(att.custom_attendance_request)

    def test_t5_multi_date_mixed_row_states_restored_per_row(self):
        """T5: Request spanning several dates with mixed row states restores each row by its own state.

        Uses ignore_validate=True because CustomAttendanceRequest.validate() rejects requests whose from_date differs from to_date.
        """
        d1, d2, d3 = self._d(3), self._d(2), self._d(1)
        att1 = self._make_attendance(d1, "Half Day", half_day_status="Absent", missing_checkout=0)
        att2 = self._make_attendance(d2, "Half Day", half_day_status="Absent", missing_checkout=1)
        initial_reason_2 = att2.custom_absent_reason
        att3 = self._make_attendance(d3, "Absent", half_day_status=None, missing_checkout=0)

        ar = self._make_and_submit_ar("Regularization", d1, to_date=d3, ignore_validate=True)
        for att in (att1, att2, att3):
            att.reload()
            self.assertEqual(att.status, "Present")
            self.assertEqual(att.custom_attendance_request, ar.name)

        ar.cancel()
        att1.reload()
        att2.reload()
        att3.reload()
        self.assertEqual(att1.status, "Half Day")
        self.assertEqual(att2.status, "Half Day")
        self.assertEqual(att2.half_day_status, "Absent")
        self.assertEqual(att2.leave_type, "Loss of Pay")
        self.assertEqual(att2.custom_absent_due_to_missing_checkout, 1)
        self.assertEqual(att2.custom_absent_reason, initial_reason_2)
        self.assertIsNone(att2.attendance_request)
        self.assertEqual(att3.status, "Absent")
        for att in (att1, att2, att3):
            self.assertIsNone(att.custom_attendance_request)

    def test_t6_on_duty_half_day_cancel_restores_half_day(self):
        """T6: On Duty request on a Half Day row -> Present -> cancel -> Half Day."""
        d = self._d(1)
        att = self._make_attendance(d, "Half Day", half_day_status="Absent", missing_checkout=0)

        ar = self._make_and_submit_ar("On Duty", d)
        att.reload()
        self.assertEqual(att.status, "Present")

        ar.cancel()
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertIsNone(att.custom_attendance_request)

    def test_t7_work_from_home_restores_and_respects_edited_status(self):
        """T7: Work From Home sets Work From Home; cancel restores Half Day, or leaves edited status unchanged."""
        d1 = self._d(2)
        att1 = self._make_attendance(d1, "Half Day", half_day_status="Absent", missing_checkout=0)
        ar1 = self._make_and_submit_ar("Work From Home", d1)
        att1.reload()
        self.assertEqual(att1.status, "Work From Home")

        ar1.cancel()
        att1.reload()
        self.assertEqual(att1.status, "Half Day")
        self.assertIsNone(att1.custom_attendance_request)

        d2 = self._d(1)
        att2 = self._make_attendance(d2, "Absent", half_day_status=None, missing_checkout=0)
        ar2 = self._make_and_submit_ar("Work From Home", d2)
        att2.reload()
        self.assertEqual(att2.status, "Work From Home")

        frappe.db.set_value("Attendance", att2.name, "status", "Present")
        ar2.cancel()
        att2.reload()
        self.assertEqual(att2.status, "Present")
        self.assertIsNone(att2.custom_attendance_request)

    def test_t8_edited_status_or_other_request_not_overwritten(self):
        """T8: Row edited after submit keeps edited status (link cleared); row linked to another request is untouched."""
        d1 = self._d(2)
        att1 = self._make_attendance(d1, "Half Day", half_day_status="Absent", missing_checkout=0)
        ar1 = self._make_and_submit_ar("Regularization", d1)
        frappe.db.set_value("Attendance", att1.name, "status", "On Leave")

        ar1.cancel()
        att1.reload()
        self.assertEqual(att1.status, "On Leave")
        self.assertIsNone(att1.custom_attendance_request)

        d2 = self._d(3)
        d3 = self._d(1)
        att2 = self._make_attendance(d2, "Absent", half_day_status=None, missing_checkout=0)
        self._make_attendance(d3, "Absent", half_day_status=None, missing_checkout=0)
        ar_other = self._make_and_submit_ar("Regularization", d2)
        ar_cancel = self._make_and_submit_ar("Regularization", d3)

        frappe.db.set_value("Attendance Request", ar_cancel.name, "from_date", d2)
        ar_cancel.reload()
        ar_cancel.cancel()

        att2.reload()
        self.assertEqual(att2.status, "Present")
        self.assertEqual(att2.custom_attendance_request, ar_other.name)

    def test_t9_late_in_permission_cancel_unchanged(self):
        """T9: Late In permission cancel clears permission tags and leaves Attendance status unchanged."""
        d = self._d(1)
        att = self._make_attendance(d, "Present", half_day_status=None, missing_checkout=0)
        checkin = frappe.get_doc(
            {
                "doctype": "Employee Checkin",
                "employee": self.emp,
                "log_type": "IN",
                "time": f"{d} 10:00:00",
            }
        )
        checkin.insert(ignore_permissions=True)

        ar = self._make_and_submit_ar("Late In", d)
        att.reload()
        self.assertEqual(att.custom_permission_type, "Late In")
        self.assertEqual(att.custom_attendance_request, ar.name)
        self.assertGreater(att.custom_permission_hours, 0)
        self.assertEqual(att.custom_permission_regularized, 1)

        ar.cancel()
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_permission_hours, 0)
        self.assertEqual(att.custom_permission_type or "", "")
        self.assertIsNone(att.custom_attendance_request)
        self.assertIsNone(att.custom_permission_request)
        self.assertEqual(att.custom_permission_regularized, 0)

    def test_t10_no_linked_row_falls_back_to_super_on_cancel(self):
        """T10: Date with no pre-existing Attendance row creates one via super().on_submit() and cancels via super().on_cancel()."""
        d = self._d(1)
        ar = self._make_and_submit_ar("Regularization", d)

        att_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": d, "attendance_request": ar.name, "docstatus": 1},
            "name",
        )
        self.assertTrue(att_name)

        ar.cancel()
        self.assertEqual(frappe.db.get_value("Attendance", att_name, "docstatus"), 2)

    def test_t11_desk_cancel_does_not_cascade_cancel_linked_half_day_attendance(self):
        """T11: Desk Cancel must not cascade-cancel pre-existing Attendance linked via custom_attendance_request."""
        import json
        from frappe.desk.form.linked_with import cancel_all_linked_docs, get_submitted_linked_docs

        d = self._d(1)
        att = self._make_attendance(d, "Half Day", half_day_status="Absent", missing_checkout=0)
        ar = self._make_and_submit_ar("Regularization", d)

        linked = get_submitted_linked_docs("Attendance Request", ar.name, ignore_doctypes_on_cancel_all=["Attendance"])
        docs = linked.get("docs") or []
        self.assertEqual(docs, [])
        if docs:
            cancel_all_linked_docs(json.dumps(docs))
        ar.cancel()

        att.reload()
        self.assertEqual(att.docstatus, 1)
        self.assertEqual(att.status, "Half Day")
        self.assertIsNone(att.custom_attendance_request)

    def test_t12_half_day_leave_with_half_day_regularization_and_cancel(self):
        """T12: Half-Day Leave (half_day_status=Absent) + Half-Day Regularization flips Other Half to Present and reverts on cancel."""
        d = self._d(2)
        la = frappe.get_doc(
            {
                "doctype": "Leave Application",
                "employee": self.emp,
                "company": TEST_COMPANY,
                "leave_type": LEAVE_TYPE_NAME,
                "from_date": d,
                "to_date": d,
                "half_day": 1,
                "half_day_date": d,
                "total_leave_days": 0.5,
                "status": "Approved",
            }
        )
        la.flags.ignore_validate = True
        la.insert(ignore_permissions=True)
        if la.docstatus == 0:
            la.submit()

        att_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": d, "docstatus": 1},
            "name",
        )
        self.assertTrue(att_name)
        frappe.db.set_value("Attendance", att_name, {"half_day_status": "Absent", "working_hours": 0.0})

        ar = frappe.get_doc(
            {
                "doctype": "Attendance Request",
                "employee": self.emp,
                "company": TEST_COMPANY,
                "shift": SHIFT_TYPE_NAME,
                "reason": "Regularization",
                "from_date": d,
                "to_date": d,
                "custom_from_time": "13:00:00",
                "custom_to_time": "16:30:00",
                "explanation": "Forgot to punch second half",
            }
        )
        ar.insert(ignore_permissions=True)
        self.assertEqual(ar.half_day, 1)
        ar.submit()

        att = frappe.get_doc("Attendance", att_name)
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Present")
        self.assertEqual(att.leave_application, la.name)
        self.assertEqual(att.leave_type, LEAVE_TYPE_NAME)
        self.assertEqual(att.custom_attendance_request, ar.name)
        self.assertAlmostEqual(float(att.working_hours), 3.5, places=1)

        ar.cancel()
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertEqual(att.leave_application, la.name)
        self.assertEqual(att.leave_type, LEAVE_TYPE_NAME)
        self.assertIsNone(att.custom_attendance_request)
        self.assertEqual(float(att.working_hours or 0), 0.0)

    def test_t13_half_day_leave_blocks_full_day_reg_and_allows_half_day_wfh(self):
        """T13: Full-Day Regularization is blocked on a Half-Day Leave date, while Half-Day WFH (without explicit half_day_date) succeeds."""
        d = self._d(3)
        la = frappe.get_doc(
            {
                "doctype": "Leave Application",
                "employee": self.emp,
                "company": TEST_COMPANY,
                "leave_type": LEAVE_TYPE_NAME,
                "from_date": d,
                "to_date": d,
                "half_day": 1,
                "half_day_date": d,
                "total_leave_days": 0.5,
                "status": "Approved",
            }
        )
        la.flags.ignore_validate = True
        la.insert(ignore_permissions=True)
        if la.docstatus == 0:
            la.submit()

        att_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": d, "docstatus": 1},
            "name",
        )
        frappe.db.set_value("Attendance", att_name, "half_day_status", "Absent")

        full_ar = frappe.get_doc(
            {
                "doctype": "Attendance Request",
                "employee": self.emp,
                "company": TEST_COMPANY,
                "shift": SHIFT_TYPE_NAME,
                "reason": "Regularization",
                "from_date": d,
                "to_date": d,
                "custom_from_time": "09:00:00",
                "custom_to_time": "18:00:00",
                "explanation": "Full day should be blocked",
            }
        )
        with self.assertRaises(frappe.ValidationError):
            full_ar.insert(ignore_permissions=True)

        wfh_ar = frappe.get_doc(
            {
                "doctype": "Attendance Request",
                "employee": self.emp,
                "company": TEST_COMPANY,
                "shift": SHIFT_TYPE_NAME,
                "reason": "Work From Home",
                "from_date": d,
                "to_date": d,
                "half_day": 1,
                "explanation": "Second half WFH",
            }
        )
        wfh_ar.insert(ignore_permissions=True)
        wfh_ar.submit()

        att = frappe.get_doc("Attendance", att_name)
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Present")
        self.assertEqual(att.leave_application, la.name)
        self.assertEqual(att.custom_attendance_request, wfh_ar.name)
