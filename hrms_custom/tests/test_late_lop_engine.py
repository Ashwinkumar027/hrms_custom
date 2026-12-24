from datetime import datetime
from unittest.mock import patch
import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import get_datetime, getdate

from hrms_custom.hrms_custom.utils.late_lop_engine import evaluate_cycle, rejudge_cycle_report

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
    """Integration tests (T01-T19) for late_lop_engine.evaluate_cycle."""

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
        cls._before_eq = set(frappe.get_all("Email Queue", pluck="name"))
        cls._before_pwa = set(frappe.get_all("PWA Notification", pluck="name"))
        cls._before_wapr = set(frappe.get_all("Workflow Action Permitted Role", pluck="name"))
        cls._before_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        cls._before_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))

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

        for reason_type in ("Missed Attendance", "Permission"):
            if not frappe.db.exists(
                "Attendance Reason Allocation",
                {"employee": cls.emp, "attendance_reason_type": reason_type, "docstatus": 1},
            ):
                ara = frappe.get_doc({
                    "doctype": "Attendance Reason Allocation",
                    "applies_to": "Employee",
                    "employee": cls.emp,
                    "company": TEST_COMPANY,
                    "attendance_reason_type": reason_type,
                    "effective_from": "2026-01-01",
                    "monthly_limit": 10,
                    "period_start_day": 26,
                })
                ara.insert(ignore_permissions=True)
                ara.submit()

        frappe.db.commit()

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        cls._cleanup_records()
        created_names = {}
        for ara in frappe.get_all("Attendance Reason Allocation", filters={"employee": cls.emp}, pluck="name"):
            created_names.setdefault("Attendance Reason Allocation", []).append(ara)
            doc = frappe.get_doc("Attendance Reason Allocation", ara)
            if doc.docstatus == 1:
                doc.cancel()
            frappe.delete_doc("Attendance Reason Allocation", ara, force=1)
        for sa in frappe.get_all("Shift Assignment", filters={"employee": cls.emp}, pluck="name"):
            created_names.setdefault("Shift Assignment", []).append(sa)
            doc = frappe.get_doc("Shift Assignment", sa)
            if doc.docstatus == 1:
                doc.cancel()
            frappe.delete_doc("Shift Assignment", sa, force=1)
        for up in frappe.get_all("User Permission", filters={"user": EMP_USER}, pluck="name"):
            created_names.setdefault("User Permission", []).append(up)
            frappe.delete_doc("User Permission", up, force=1)
        if getattr(cls, "emp", None) and frappe.db.exists("Employee", cls.emp):
            created_names.setdefault("Employee", []).append(cls.emp)
            frappe.delete_doc("Employee", cls.emp, force=1)
        if frappe.db.exists("User", EMP_USER):
            created_names.setdefault("User", []).append(EMP_USER)
            for contact_name in frappe.get_all("Contact", filters={"email_id": EMP_USER}, pluck="name"):
                created_names.setdefault("Contact", []).append(contact_name)
                frappe.delete_doc("Contact", contact_name, force=1)
            if frappe.db.exists("Notification Settings", EMP_USER):
                created_names.setdefault("Notification Settings", []).append(EMP_USER)
                frappe.delete_doc("Notification Settings", EMP_USER, force=1)
            frappe.delete_doc("User", EMP_USER, force=1)
        for st in (SHIFT_MAIN, SHIFT_DISABLED, "_Test Late LOP 10AM Shift"):
            if frappe.db.exists("Shift Type", st):
                created_names.setdefault("Shift Type", []).append(st)
                frappe.delete_doc("Shift Type", st, force=1)
        for hla in frappe.get_all(
            "Holiday List Assignment",
            filters={"applicable_for": "Company", "assigned_to": TEST_COMPANY},
            pluck="name",
        ):
            created_names.setdefault("Holiday List Assignment", []).append(hla)
            doc = frappe.get_doc("Holiday List Assignment", hla)
            if doc.docstatus == 1:
                doc.cancel()
            frappe.delete_doc("Holiday List Assignment", hla, force=1)
        if frappe.db.exists("Holiday List", HOLIDAY_LIST_NAME):
            created_names.setdefault("Holiday List", []).append(HOLIDAY_LIST_NAME)
            frappe.delete_doc("Holiday List", HOLIDAY_LIST_NAME, force=1)
        if frappe.db.table_exists("Tracora Employee") and getattr(cls, "emp", None):
            for te in frappe.get_all("Tracora Employee", filters={"name": cls.emp}, pluck="name"):
                created_names.setdefault("Tracora Employee", []).append(te)
                frappe.delete_doc("Tracora Employee", te, force=1)
        if frappe.db.table_exists("Tracora Department"):
            for td in frappe.get_all("Tracora Department", filters={"name": ["like", f"% - {TEST_COMPANY_ABBR}"]}, pluck="name"):
                created_names.setdefault("Tracora Department", []).append(td)
                frappe.delete_doc("Tracora Department", td, force=1)
        if frappe.db.table_exists("Tracora Company") and frappe.db.exists("Tracora Company", TEST_COMPANY):
            created_names.setdefault("Tracora Company", []).append(TEST_COMPANY)
            frappe.delete_doc("Tracora Company", TEST_COMPANY, force=1)
        if frappe.db.exists("Company", TEST_COMPANY):
            created_names.setdefault("Company", []).append(TEST_COMPANY)
            frappe.delete_doc("Company", TEST_COMPANY, force=1)
        cls._cleanup_audit_logs(created_names)
        after_eq = set(frappe.get_all("Email Queue", pluck="name"))
        for eq_name in sorted(after_eq - getattr(cls, "_before_eq", after_eq)):
            if frappe.db.exists("Email Queue", eq_name):
                frappe.delete_doc("Email Queue", eq_name, force=True, ignore_permissions=True)
        after_pwa = set(frappe.get_all("PWA Notification", pluck="name"))
        for pwa_name in sorted(after_pwa - getattr(cls, "_before_pwa", after_pwa)):
            if frappe.db.exists("PWA Notification", pwa_name):
                frappe.delete_doc("PWA Notification", pwa_name, force=True, ignore_permissions=True)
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

    @classmethod
    def _cleanup_audit_logs(cls, created_names):
        for dt, names in created_names.items():
            if not names:
                continue
            for v in frappe.get_all("Version", filters={"ref_doctype": dt, "docname": ["in", names]}, pluck="name"):
                frappe.delete_doc("Version", v, force=1)
            for c in frappe.get_all("Comment", filters={"reference_doctype": dt, "reference_name": ["in", names]}, pluck="name"):
                frappe.delete_doc("Comment", c, force=1)
            for pl in frappe.get_all("Permission Log", filters={"for_doctype": dt, "for_document": ["in", names]}, pluck="name"):
                frappe.delete_doc("Permission Log", pl, force=1)
                for pl_dc in frappe.get_all(
                    "Comment",
                    filters={"comment_type": "Deleted", "reference_doctype": "Permission Log", "subject": f"Permission Log {pl}"},
                    pluck="name",
                ):
                    frappe.delete_doc("Comment", pl_dc, force=1)
                    for c_dd in frappe.get_all(
                        "Deleted Document",
                        filters={"deleted_doctype": "Comment", "deleted_name": pl_dc},
                        pluck="name",
                    ):
                        frappe.delete_doc("Deleted Document", c_dd, force=1)
                for pl_dd in frappe.get_all(
                    "Deleted Document",
                    filters={"deleted_doctype": "Permission Log", "deleted_name": pl},
                    pluck="name",
                ):
                    frappe.delete_doc("Deleted Document", pl_dd, force=1)
            for dd in frappe.get_all("Deleted Document", filters={"deleted_doctype": dt, "deleted_name": ["in", names]}, pluck="name"):
                for dc in frappe.get_all(
                    "Comment",
                    filters={
                        "comment_type": "Deleted",
                        "reference_doctype": dt,
                        "subject": ["in", [f"{dt} {n}" for n in names]],
                    },
                    pluck="name",
                ):
                    frappe.delete_doc("Comment", dc, force=1)
                    for c_dd in frappe.get_all(
                        "Deleted Document",
                        filters={"deleted_doctype": "Comment", "deleted_name": dc},
                        pluck="name",
                    ):
                        frappe.delete_doc("Deleted Document", c_dd, force=1)
                frappe.delete_doc("Deleted Document", dd, force=1)

    @classmethod
    def _cleanup_records(cls):
        if not getattr(cls, "emp", None):
            return
        created_names = {}
        for dt in ("Attendance", "Attendance Request", "Leave Application", "Leave Ledger Entry", "Leave Allocation", "Employee Checkin"):
            for name in frappe.get_all(dt, filters={"employee": cls.emp}, pluck="name"):
                created_names.setdefault(dt, []).append(name)
                doc = frappe.get_doc(dt, name)
                if doc.docstatus == 1:
                    doc.cancel()
                frappe.delete_doc(dt, name, force=1)
        cls._cleanup_audit_logs(created_names)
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
        custom_permission_regularized=0,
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
        if custom_permission_regularized:
            att.custom_permission_regularized = custom_permission_regularized
        att.insert(ignore_permissions=True)
        att.submit()
        return att

    def _make_approved_regularization(self, att_date, ignore_validate=True, from_time="09:00:00", to_time="18:00:00"):
        ar = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": att_date,
            "to_date": att_date,
            "reason": "Regularization",
            "custom_from_time": from_time,
            "custom_to_time": to_time,
            "explanation": "Test regularization",
        })
        if ignore_validate:
            # FORCED (validation bypassed): stock AttendanceRequest.validate blocks
            # Regularization when a Present Attendance row already exists (Skip/ValidationError).
            ar.flags.ignore_validate = True
        ar.insert(ignore_permissions=True)
        ar.submit()
        return ar

    def _submit_half_day_leave(self, att_date):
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
        return la, att_name

    def _make_half_day_leave_attendance(self, att_date):
        la, att_name = self._submit_half_day_leave(att_date)
        self.assertIsNotNone(att_name, "Leave Application on_submit did not create Attendance row")
        # FORCED: db.set_value sets working_hours/in_time/out_time on the leave-created row.
        frappe.db.set_value(
            "Attendance",
            att_name,
            {"working_hours": 3.0, "in_time": get_datetime(f"{att_date} 09:20:00"), "out_time": get_datetime(f"{att_date} 12:20:00")},
            update_modified=False,
        )
        return frappe.get_doc("Attendance", att_name), la

    def test_t01_arrival_0910_no_change(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:10:00")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(len(res), 1)
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_late_grace_used, 0)
        self.assertEqual(att.custom_late_lop_applied, 0)

    def test_t02_grace_period_boundary(self):
        att_exact_boundary = self._make_attendance("2026-11-02", in_time_hms="09:16:00")
        att_after_boundary = self._make_attendance("2026-11-03", in_time_hms="09:16:01")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 2)
        att_exact_boundary.reload()
        att_after_boundary.reload()
        self.assertEqual(att_exact_boundary.status, "Present")
        self.assertEqual(att_exact_boundary.custom_late_grace_used, 1)
        self.assertEqual(att_exact_boundary.custom_late_lop_applied, 0)
        self.assertEqual(att_after_boundary.status, "Present")
        self.assertEqual(att_after_boundary.custom_late_grace_used, 1)
        self.assertEqual(att_after_boundary.custom_late_lop_applied, 0)

    def test_t03_time_limit_boundary(self):
        att_exact_limit = self._make_attendance("2026-11-02", in_time_hms="09:31:00")
        att_over_limit = self._make_attendance("2026-11-03", in_time_hms="09:31:01")
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 2)
        att_exact_limit.reload()
        att_over_limit.reload()
        self.assertEqual(att_exact_limit.status, "Half Day")
        self.assertEqual(att_exact_limit.half_day_status, "Absent")
        self.assertEqual(att_exact_limit.leave_type, "Loss of Pay")
        self.assertEqual(att_exact_limit.custom_late_lop_applied, 1)
        self.assertEqual(att_exact_limit.custom_late_grace_used, 0)
        self.assertEqual(att_over_limit.status, "Half Day")
        self.assertEqual(att_over_limit.half_day_status, "Absent")
        self.assertEqual(att_over_limit.leave_type, "Loss of Pay")
        self.assertEqual(att_over_limit.custom_late_lop_applied, 1)
        self.assertEqual(att_over_limit.custom_late_grace_used, 0)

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
        # FORCED (validation bypassed): ignore_validate=True because existing Present row blocks Regularization.
        att = self._make_attendance("2026-11-02", in_time_hms="09:25:00")
        before_submit = (
            att.status,
            att.leave_type,
            att.half_day_status,
            att.custom_attendance_request,
            att.custom_late_grace_used,
            att.custom_late_lop_applied,
        )
        req = self._make_approved_regularization("2026-11-02", ignore_validate=True)
        att.reload()
        after_submit = (
            att.status,
            att.leave_type,
            att.half_day_status,
            att.custom_attendance_request,
            att.custom_late_grace_used,
            att.custom_late_lop_applied,
        )
        # Fixed behavior: approving Regularization on a Present row links the AR while preserving status and flags.
        self.assertEqual(
            after_submit,
            (
                before_submit[0],
                before_submit[1],
                before_submit[2],
                req.name,
                before_submit[4],
                before_submit[5],
            ),
        )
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
        # FORCED: _make_half_day_leave_attendance overrides in_time/out_time/working_hours via db.set_value.
        att, la = self._make_half_day_leave_attendance("2026-11-02")
        self.assertEqual(att.leave_application, la.name)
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
        ctrl = self._make_attendance("2026-11-03", in_time_hms="09:40:00", shift=SHIFT_MAIN)
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["attendance"], ctrl.name)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)
        ctrl.reload()
        self.assertEqual(ctrl.status, "Half Day")
        self.assertEqual(ctrl.leave_type, "Loss of Pay")
        self.assertEqual(ctrl.custom_late_lop_applied, 1)

    def test_t13_absent_on_leave_wfh_untouched(self):
        att_abs = self._make_attendance("2026-11-02", in_time_hms=None, out_time_hms=None, working_hours=0.0, status="Absent")
        att_ol = self._make_attendance("2026-11-03", in_time_hms=None, out_time_hms=None, working_hours=0.0, status="On Leave", leave_type="Loss of Pay")
        att_wfh = self._make_attendance("2026-11-04", in_time_hms="09:40:00", status="Work From Home")
        ctrl = self._make_attendance("2026-11-05", in_time_hms="09:40:00", shift=SHIFT_MAIN)
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["attendance"], ctrl.name)
        for att, expected_status in ((att_abs, "Absent"), (att_ol, "On Leave"), (att_wfh, "Work From Home")):
            att.reload()
            self.assertEqual(att.status, expected_status)
            self.assertEqual(att.custom_late_lop_applied, 0)
            self.assertEqual(att.custom_late_grace_used, 0)
        ctrl.reload()
        self.assertEqual(ctrl.status, "Half Day")
        self.assertEqual(ctrl.leave_type, "Loss of Pay")
        self.assertEqual(ctrl.custom_late_lop_applied, 1)

    def test_t14_rows_outside_cycle_ignored(self):
        att_before = self._make_attendance("2026-10-25", in_time_hms="09:40:00")
        att_after = self._make_attendance("2026-11-26", in_time_hms="09:40:00")
        ctrl = self._make_attendance("2026-11-02", in_time_hms="09:40:00", shift=SHIFT_MAIN)
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["attendance"], ctrl.name)
        for att in (att_before, att_after):
            att.reload()
            self.assertEqual(att.status, "Present")
            self.assertEqual(att.custom_late_lop_applied, 0)
            self.assertEqual(att.custom_late_grace_used, 0)
        ctrl.reload()
        self.assertEqual(ctrl.status, "Half Day")
        self.assertEqual(ctrl.leave_type, "Loss of Pay")
        self.assertEqual(ctrl.custom_late_lop_applied, 1)

    def test_t15_permission_regularized_at_insert_excused(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:40:00", custom_permission_regularized=1)
        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 1)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_late_grace_used, 0)
        self.assertEqual(att.custom_late_lop_applied, 0)

    def test_t16_lop_then_permission_regularized_reversed(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:40:00")
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.custom_late_lop_applied, 1)

        # FORCED: db.set_value sets custom_permission_regularized on submitted Attendance.
        frappe.db.set_value("Attendance", att.name, "custom_permission_regularized", 1, update_modified=False)
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.leave_type)
        self.assertIsNone(att.half_day_status)
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)

    def test_t17_six_late_days_then_earliest_request_clears_grace_on_earliest(self):
        dates = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09"]
        atts = [self._make_attendance(d, in_time_hms="09:20:00") for d in dates]
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)

        # FORCED (validation bypassed): ignore_validate=True because earliest day is Present.
        self._make_approved_regularization("2026-11-02", ignore_validate=True)
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)

        for att in atts:
            att.reload()
        self.assertEqual([a.custom_late_grace_used for a in atts], [0, 1, 1, 1, 1, 1])
        self.assertEqual([a.custom_late_lop_applied for a in atts], [0, 0, 0, 0, 0, 0])
        self.assertEqual([a.status for a in atts], ["Present"] * 6)

    def test_t18_lop_then_half_day_leave_submitted_engine_skips(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:40:00")
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.custom_late_lop_applied, 1)

        la, att_name = self._submit_half_day_leave("2026-11-02")
        self.assertEqual(att_name, att.name)
        att.reload()
        self.assertEqual(att.leave_application, la.name)
        before = (
            att.status,
            att.leave_type,
            att.half_day_status,
            att.leave_application,
            att.custom_late_lop_applied,
            att.custom_late_grace_used,
        )

        res = evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        self.assertEqual(len(res), 1)
        self.assertFalse(res[0]["changed"])
        self.assertIn("leave", res[0]["reason"].lower())

        att.reload()
        after = (
            att.status,
            att.leave_type,
            att.half_day_status,
            att.leave_application,
            att.custom_late_lop_applied,
            att.custom_late_grace_used,
        )
        self.assertEqual(before, after)

    def test_t19_lop_then_real_regularization_without_ignore_validate(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:40:00")
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.custom_late_lop_applied, 1)

        # Full-day Regularization excuses Late In -> reversed to Present.
        req = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": "2026-11-02",
            "to_date": "2026-11-02",
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "Full-day regularization restores Present",
        }).insert(ignore_permissions=True)
        req.submit()
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.leave_type)
        self.assertIsNone(att.half_day_status)
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)

    def test_t20_shift_process_runs_engine_for_current_cycle_only(self):
        from frappe.utils import add_months, nowdate
        today = getdate(nowdate())
        cur_start = today.replace(day=26) if today.day >= 26 else add_months(today, -1).replace(day=26)
        cur_date = str(cur_start)
        prev_date = "2026-10-20"

        att_prev = self._make_attendance(prev_date, in_time_hms="09:40:00")
        ck_in = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{cur_date} 09:40:00"),
            "log_type": "IN",
            "shift": SHIFT_MAIN,
        }).insert(ignore_permissions=True)
        ck_out = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{cur_date} 18:30:00"),
            "log_type": "OUT",
            "shift": SHIFT_MAIN,
        }).insert(ignore_permissions=True)

        shift_doc = frappe.get_doc("Shift Type", SHIFT_MAIN)
        shift_doc._process([
            frappe._dict({
                "employee": self.emp,
                "shift_start": get_datetime(f"{cur_date} 09:00:00"),
                "time": ck_in.time,
                "log_type": "IN",
                "name": ck_in.name,
                "skip_auto_attendance": 0,
                "shift_actual_start": get_datetime(f"{cur_date} 07:00:00"),
                "shift_actual_end": get_datetime(f"{cur_date} 20:00:00"),
                "shift_end": get_datetime(f"{cur_date} 18:00:00"),
                "overtime_type": None,
            }),
            frappe._dict({
                "employee": self.emp,
                "shift_start": get_datetime(f"{cur_date} 09:00:00"),
                "time": ck_out.time,
                "log_type": "OUT",
                "name": ck_out.name,
                "skip_auto_attendance": 0,
                "shift_actual_start": get_datetime(f"{cur_date} 07:00:00"),
                "shift_actual_end": get_datetime(f"{cur_date} 20:00:00"),
                "shift_end": get_datetime(f"{cur_date} 18:00:00"),
                "overtime_type": None,
            }),
        ])

        att_cur_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": cur_date, "docstatus": 1},
            "name",
        )
        self.assertIsNotNone(att_cur_name)
        att_cur = frappe.get_doc("Attendance", att_cur_name)
        att_prev.reload()
        self.assertEqual(att_cur.status, "Half Day")
        self.assertEqual(att_cur.leave_type, "Loss of Pay")
        self.assertEqual(att_cur.custom_late_lop_applied, 1)
        self.assertEqual(att_prev.status, "Present")
        self.assertEqual(att_prev.custom_late_lop_applied, 0)

    def test_t21_lop_then_approved_late_in_permission_restores_full_day_present(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:40:00", out_time_hms="18:30:00", working_hours=8.83)
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.custom_late_lop_applied, 1)

        ck = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime("2026-11-02 09:40:00"),
            "log_type": "IN",
            "shift": SHIFT_MAIN,
        })
        ck.insert(ignore_permissions=True)

        ar = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": "2026-11-02",
            "to_date": "2026-11-02",
            "reason": "Late In",
            "explanation": "Approved late in permission",
        })
        ar.insert(ignore_permissions=True)
        ar.submit()

        att.reload()
        self.assertEqual(att.custom_permission_regularized, 1)

        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.leave_type)
        self.assertIsNone(att.half_day_status)
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)

    def test_t22_missing_checkout_after_late_lop_clears_late_flags_and_not_reversed_by_permission(self):
        from frappe.utils import add_to_date, nowdate
        import hrms_custom.hrms_custom.utils.force_absent_missing_checkout as famc

        past_date = str(add_to_date(nowdate(), days=-2))
        cycle_start = str(add_to_date(nowdate(), days=-10))
        cycle_end = str(add_to_date(nowdate(), days=10))

        att_late = self._make_attendance(past_date, in_time_hms="09:40:00")
        ck_out = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(f"{past_date} 18:00:00"),
            "log_type": "OUT",
            "custom_auto_closed": 1,
        }).insert(ignore_permissions=True)
        # FORCED: db.set_value links Employee Checkin to submitted Attendance.
        frappe.db.set_value("Employee Checkin", ck_out.name, "attendance", att_late.name, update_modified=False)

        evaluate_cycle(self.emp, cycle_start, cycle_end, apply=True)
        att_late.reload()
        self.assertEqual(att_late.custom_late_lop_applied, 1)

        famc.execute()
        att_late.reload()
        self.assertEqual(att_late.status, "Half Day")
        self.assertEqual(att_late.leave_type, "Loss of Pay")
        self.assertEqual(att_late.custom_absent_due_to_missing_checkout, 1)
        self.assertEqual(att_late.custom_late_lop_applied, 0)
        self.assertEqual(att_late.custom_late_grace_used, 0)

        # FORCED: db.set_value sets custom_permission_regularized on submitted Attendance.
        frappe.db.set_value("Attendance", att_late.name, "custom_permission_regularized", 1, update_modified=False)
        evaluate_cycle(self.emp, cycle_start, cycle_end, apply=True)
        att_late.reload()
        self.assertEqual(att_late.status, "Half Day")
        self.assertEqual(att_late.leave_type, "Loss of Pay")
        self.assertEqual(att_late.custom_absent_due_to_missing_checkout, 1)
        self.assertEqual(att_late.custom_late_lop_applied, 0)
        self.assertEqual(att_late.custom_late_grace_used, 0)
        self.assertTrue(ck_out.name)

    def test_t23_rejudge_report_dry_run_includes_leaver_and_writes_nothing(self):
        att_grace = self._make_attendance("2026-11-02", in_time_hms="09:20:00")
        att_lop = self._make_attendance("2026-11-03", in_time_hms="09:40:00")

        # FORCED: db.set_value marks test employee as Left to verify leaver inclusion.
        frappe.db.set_value(
            "Employee",
            self.emp,
            {"status": "Left", "relieving_date": "2026-11-15"},
            update_modified=False,
        )
        try:
            report = rejudge_cycle_report(CYCLE_START, CYCLE_END, apply=False)
        finally:
            frappe.db.set_value(
                "Employee",
                self.emp,
                {"status": "Active", "relieving_date": None},
                update_modified=False,
            )

        emp_rows = [e for e in report["employees"] if e["employee"] == self.emp]
        self.assertEqual(len(emp_rows), 1)
        emp_row = emp_rows[0]
        self.assertEqual(emp_row["status"], "Left")
        self.assertEqual(emp_row["changed_rows"], 2)
        self.assertEqual(emp_row["grace_days_used"], 1)
        self.assertEqual(emp_row["old_lop_half_days"], 0.0)
        self.assertEqual(emp_row["new_lop_half_days"], 0.5)
        self.assertEqual(emp_row["delta_lop_half_days"], 0.5)

        att_grace.reload()
        att_lop.reload()
        self.assertEqual(att_grace.status, "Present")
        self.assertEqual(att_grace.custom_late_grace_used, 0)
        self.assertEqual(att_lop.status, "Present")
        self.assertEqual(att_lop.custom_late_lop_applied, 0)

    def test_t24_rejudge_report_excludes_leave_application_rows_from_deduction_counts(self):
        att_leave = self._make_attendance("2026-11-02", in_time_hms="09:40:00")
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        la, _ = self._submit_half_day_leave("2026-11-02")
        att_leave.reload()
        self.assertEqual(att_leave.leave_application, la.name)
        self.assertEqual(att_leave.custom_late_lop_applied, 0)
        # Simulate a legacy row with stale flag to verify rejudge_cycle_report still excludes leave_application rows
        frappe.db.set_value("Attendance", att_leave.name, "custom_late_lop_applied", 1)

        self._make_attendance("2026-11-03", in_time_hms="09:40:00")

        report = rejudge_cycle_report(CYCLE_START, CYCLE_END, apply=False)
        emp_rows = [e for e in report["employees"] if e["employee"] == self.emp]
        self.assertEqual(len(emp_rows), 1)
        emp_row = emp_rows[0]
        self.assertEqual(emp_row["evaluated_rows"], 1)
        self.assertEqual(emp_row["changed_rows"], 1)
        self.assertEqual(emp_row["old_lop_half_days"], 0.0)
        self.assertEqual(emp_row["new_lop_half_days"], 0.5)
        self.assertEqual(emp_row["delta_lop_half_days"], 0.5)

    def test_E1_evaluate_cycle_updates_modified_timestamp(self):
        att = self._make_attendance("2026-11-02", in_time_hms="09:40:00")
        # FORCED: backdate modified to verify evaluate_cycle(apply=True) writes update_modified=True.
        frappe.db.set_value("Attendance", att.name, "modified", "2026-01-01 00:00:00", update_modified=False)
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertGreater(
            str(att.modified),
            "2026-01-01 00:00:00",
            f"Expected modified > 2026-01-01 00:00:00, got {att.modified}",
        )

    def test_E2_STRUCTURAL_for_update_query_has_deterministic_order_by(self):
        """STRUCTURAL (weak): inspects SQL text passed to frappe.db.sql for FOR UPDATE ordering."""
        from unittest.mock import patch

        self._make_attendance("2026-11-02", in_time_hms="09:40:00")
        captured_sql = []
        orig_sql = frappe.db.sql

        def spy_sql(query, values=None, *args, **kwargs):
            if isinstance(query, str) and "for update" in query.lower():
                captured_sql.append(query)
            return orig_sql(query, values, *args, **kwargs)

        with patch.object(frappe.db, "sql", side_effect=spy_sql):
            evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)

        self.assertTrue(captured_sql, "Expected a FOR UPDATE query in evaluate_cycle(apply=True)")
        normalized = " ".join(captured_sql[0].lower().split())
        self.assertIn("order by attendance_date asc, name asc", normalized)

    def _in_time_with_offset(self, att_date, minutes=0, seconds=0):
        from datetime import timedelta

        start_time = frappe.db.get_value("Shift Type", SHIFT_MAIN, "start_time")
        shift_start = get_datetime(f"{att_date} {start_time}")
        return (shift_start + timedelta(minutes=minutes, seconds=seconds)).strftime("%H:%M:%S")

    def test_B1_boundary_00_00_is_on_time(self):
        att = self._make_attendance("2026-11-02", in_time_hms=self._in_time_with_offset("2026-11-02", 0, 0))
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.leave_type)
        self.assertIsNone(att.half_day_status)
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)

    def test_B2_boundary_15_59_is_on_time(self):
        att = self._make_attendance("2026-11-02", in_time_hms=self._in_time_with_offset("2026-11-02", 15, 59))
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.leave_type)
        self.assertIsNone(att.half_day_status)
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)

    def test_B3_boundary_16_00_is_late_grace_day(self):
        att = self._make_attendance("2026-11-02", in_time_hms=self._in_time_with_offset("2026-11-02", 16, 0))
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.leave_type)
        self.assertIsNone(att.half_day_status)
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 1)

    def test_B4_boundary_30_59_is_late_grace_day(self):
        att = self._make_attendance("2026-11-02", in_time_hms=self._in_time_with_offset("2026-11-02", 30, 59))
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertIsNone(att.leave_type)
        self.assertIsNone(att.half_day_status)
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 1)

    def test_B5_boundary_31_00_is_half_day_lop(self):
        att = self._make_attendance("2026-11-02", in_time_hms=self._in_time_with_offset("2026-11-02", 31, 0))
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertEqual(att.leave_type, "Loss of Pay")
        self.assertEqual(att.custom_late_lop_applied, 1)
        self.assertEqual(att.custom_late_grace_used, 0)

    def test_B6_boundary_16_00_after_grace_exhausted_is_half_day_lop(self):
        prior_dates = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
        prior_atts = [
            self._make_attendance(d, in_time_hms=self._in_time_with_offset(d, 20, 0))
            for d in prior_dates
        ]
        sixth = self._make_attendance("2026-11-09", in_time_hms=self._in_time_with_offset("2026-11-09", 16, 0))
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        for att in prior_atts:
            att.reload()
            self.assertEqual(att.custom_late_grace_used, 1)
            self.assertEqual(att.custom_late_lop_applied, 0)
        sixth.reload()
        self.assertEqual(sixth.status, "Half Day")
        self.assertEqual(sixth.half_day_status, "Absent")
        self.assertEqual(sixth.leave_type, "Loss of Pay")
        self.assertEqual(sixth.custom_late_lop_applied, 1)
        self.assertEqual(sixth.custom_late_grace_used, 0)

    def test_B7_rejudge_cycle_report_lwp_case_insensitive(self):
        from unittest.mock import patch

        self._make_attendance("2026-11-02", in_time_hms=self._in_time_with_offset("2026-11-02", 40, 0))
        real_get_all = frappe.get_all

        def fake_get_all(doctype, *args, **kwargs):
            if doctype == "Leave Type":
                return ["Loss Of Pay"]
            return real_get_all(doctype, *args, **kwargs)

        with patch("frappe.get_all", side_effect=fake_get_all):
            rep = rejudge_cycle_report(CYCLE_START, CYCLE_END, apply=False)

        emp_rows = [e for e in rep["employees"] if e["employee"] == self.emp]
        self.assertEqual(len(emp_rows), 1)
        self.assertEqual(emp_rows[0]["new_lop_half_days"], 0.5)

    def test_t25_non_0900_shift_start_time_uses_shift_start(self):
        shift_10am = "_Test Late LOP 10AM Shift"
        if not frappe.db.exists("Shift Type", shift_10am):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": shift_10am,
                "shift_type_name": shift_10am,
                "start_time": "10:00:00",
                "end_time": "19:00:00",
                "enable_late_entry_marking": 1,
                "late_entry_grace_period": 16,
                "custom_late_entry_grace_days": 5,
                "custom_late_entry_grace_day_time_limit": 31,
                "working_hours_threshold_for_half_day": 8,
                "holiday_list": HOLIDAY_LIST_NAME,
                "enable_auto_attendance": 0,
            }).insert(ignore_permissions=True)

        att_on_time = self._make_attendance(
            "2026-11-02", in_time_hms="10:15:59", out_time_hms="19:00:00", shift=shift_10am
        )
        att_grace = self._make_attendance(
            "2026-11-03", in_time_hms="10:16:00", out_time_hms="19:00:00", shift=shift_10am
        )
        att_lop = self._make_attendance(
            "2026-11-04", in_time_hms="10:31:00", out_time_hms="19:00:00", shift=shift_10am
        )
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)

        att_on_time.reload()
        att_grace.reload()
        att_lop.reload()
        self.assertEqual(att_on_time.status, "Present")
        self.assertEqual(att_on_time.custom_late_grace_used, 0)
        self.assertEqual(att_on_time.custom_late_lop_applied, 0)
        self.assertEqual(att_grace.status, "Present")
        self.assertEqual(att_grace.custom_late_grace_used, 1)
        self.assertEqual(att_grace.custom_late_lop_applied, 0)
        self.assertEqual(att_lop.status, "Half Day")
        self.assertEqual(att_lop.half_day_status, "Absent")
        self.assertEqual(att_lop.leave_type, "Loss of Pay")
        self.assertEqual(att_lop.custom_late_lop_applied, 1)

    def test_t26_half_day_paid_leave_clears_stale_late_lop_and_patch_backfills(self):
        from hrms_custom.patches.v1_0.clear_stale_late_lop_on_paid_leave import execute as run_backfill

        att = self._make_attendance("2026-11-02", in_time_hms="09:40:00", out_time_hms="18:20:00")
        evaluate_cycle(self.emp, CYCLE_START, CYCLE_END, apply=True)
        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.custom_late_lop_applied, 1)

        la, _ = self._submit_half_day_leave("2026-11-02")

        att.reload()
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.leave_application, la.name)
        self.assertEqual(att.half_day_status, "Present")
        self.assertEqual(att.custom_late_lop_applied, 0)
        self.assertEqual(att.custom_late_grace_used, 0)

        # Simulate a legacy row stuck with custom_late_lop_applied=1 and verify backfill clears it
        frappe.db.set_value("Attendance", att.name, "custom_late_lop_applied", 1)
        res = run_backfill(dry_run=False)
        self.assertGreaterEqual(res["updated"], 1)
        att.reload()
        self.assertEqual(att.custom_late_lop_applied, 0)
