import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import getdate

TEST_COMPANY = "_Test Stage1 Int Company"
TEST_COMPANY_ABBR = "_TS1I"
HOLIDAY_LIST_NAME = "_Test Stage1 Int Holiday List"
SHIFT_TYPE_NAME = "_Test Stage1 Int Shift"
LEAVE_TYPE_NAME = "_Test Stage1 Int LWP"

# Fixed past test dates (< 2026-12-02); these tests run as Administrator and do not depend on the payroll cycle.
DATE_C2 = "2026-11-24"
DATE_C1 = "2026-11-26"
DATE_I4 = "2026-11-27"
DATE_I1 = "2026-11-28"
DATE_I2_A = "2026-11-29"
DATE_I2_B = "2026-11-30"
DATE_I3 = "2026-12-01"
DATES_I5 = ("2026-11-21", "2026-11-22", "2026-11-23")


class TestStage1Integration(IntegrationTestCase):
    """Stage 1 integration tests I1-I3 (regularization cancel restore and leave guard)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls._class_created = []

        if not frappe.db.exists("Company", TEST_COMPANY):
            frappe.get_doc({
                "doctype": "Company",
                "company_name": TEST_COMPANY,
                "abbr": TEST_COMPANY_ABBR,
                "default_currency": "INR",
                "country": "India",
            }).insert(ignore_permissions=True)
            cls._class_created.append(("Company", TEST_COMPANY))

        if not frappe.db.exists("Holiday List", HOLIDAY_LIST_NAME):
            frappe.get_doc({
                "doctype": "Holiday List",
                "holiday_list_name": HOLIDAY_LIST_NAME,
                "from_date": "2026-01-01",
                "to_date": "2026-12-31",
                "country": "India",
            }).insert(ignore_permissions=True)
            cls._class_created.append(("Holiday List", HOLIDAY_LIST_NAME))

        hla_name = frappe.db.get_value(
            "Holiday List Assignment",
            {"applicable_for": "Company", "assigned_to": TEST_COMPANY, "docstatus": 1},
            "name",
        )
        if not hla_name:
            hla = frappe.get_doc({
                "doctype": "Holiday List Assignment",
                "applicable_for": "Company",
                "assigned_to": TEST_COMPANY,
                "holiday_list": HOLIDAY_LIST_NAME,
                "from_date": "2026-01-01",
            }).insert(ignore_permissions=True)
            hla.submit()
            cls._class_created.append(("Holiday List Assignment", hla.name))

        if not frappe.db.exists("Shift Type", SHIFT_TYPE_NAME):
            frappe.get_doc({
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
            }).insert(ignore_permissions=True)
            cls._class_created.append(("Shift Type", SHIFT_TYPE_NAME))

        emp = frappe.get_doc({
            "doctype": "Employee",
            "first_name": "Stage1Int",
            "last_name": "Tester",
            "gender": "Male",
            "date_of_birth": "1992-01-01",
            "date_of_joining": "2025-01-01",
            "company": TEST_COMPANY,
            "holiday_list": HOLIDAY_LIST_NAME,
            "status": "Active",
            "default_shift": SHIFT_TYPE_NAME,
            "employee_number": "EMP-STAGE1-INT-001",
            "custom_roles_responsibilities": "Test Roles",
            "ctc": 500000,
        }).insert(ignore_permissions=True)
        cls.emp = emp.name
        cls._class_created.append(("Employee", cls.emp))

        sa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": cls.emp,
            "shift_type": SHIFT_TYPE_NAME,
            "company": TEST_COMPANY,
            "start_date": "2026-01-01",
            "status": "Active",
        }).insert(ignore_permissions=True)
        sa.submit()
        cls._class_created.append(("Shift Assignment", sa.name))

        for rt, behavior in [
            ("Work From Home Allowance", "Creates Attendance"),
            ("Permission", "Tags Existing Attendance"),
            ("Missed Attendance", "Creates Attendance"),
            ("On Duty", "Creates Attendance"),
        ]:
            if not frappe.db.exists("Attendance Reason Type", rt):
                frappe.get_doc({
                    "doctype": "Attendance Reason Type",
                    "name": rt,
                    "type_name": rt,
                    "attendance_behavior": behavior,
                    "is_active": 1,
                }).insert(ignore_permissions=True)
                cls._class_created.append(("Attendance Reason Type", rt))

        for r_name, rt in [
            ("Work From Home", "Work From Home Allowance"),
            ("Late In", "Permission"),
            ("Regularization", "Missed Attendance"),
            ("On Duty", "On Duty"),
        ]:
            if not frappe.db.exists("Attendance Reason", r_name):
                frappe.get_doc({
                    "doctype": "Attendance Reason",
                    "name": r_name,
                    "reason_name": r_name,
                    "attendance_reason_type": rt,
                    "is_active": 1,
                }).insert(ignore_permissions=True)
                cls._class_created.append(("Attendance Reason", r_name))

        alloc = frappe.get_doc({
            "doctype": "Attendance Reason Allocation",
            "applies_to": "Company",
            "company": TEST_COMPANY,
            "attendance_reason_type": "Missed Attendance",
            "effective_from": "2026-01-01",
            "monthly_limit": 20,
            "period_start_day": 26,
        }).insert(ignore_permissions=True)
        alloc.submit()
        cls._class_created.append(("Attendance Reason Allocation", alloc.name))

        if not frappe.db.exists("Leave Type", LEAVE_TYPE_NAME):
            frappe.get_doc({
                "doctype": "Leave Type",
                "leave_type_name": LEAVE_TYPE_NAME,
                "is_lwp": 1,
                "allow_negative": 1,
            }).insert(ignore_permissions=True)
            cls._class_created.append(("Leave Type", LEAVE_TYPE_NAME))

        frappe.db.commit()

    @classmethod
    def _delete_audit_rows_for_names(cls, names):
        if not names:
            return
        for dt, col in (
            ("Version", "docname"),
            ("Comment", "reference_name"),
            ("Deleted Document", "deleted_name"),
            ("Permission Log", "for_value"),
            ("User Permission", "for_value"),
            ("PWA Notification", "reference_document_name"),
        ):
            if frappe.db.exists("DocType", dt) and frappe.db.has_column(dt, col):
                for row_name in frappe.get_all(dt, filters={col: ["in", names]}, pluck="name"):
                    frappe.delete_doc(dt, row_name, force=True, ignore_permissions=True)

    @classmethod
    def _delete_docs_list(cls, doc_list):
        frappe.set_user("Administrator")
        names = list({n for _, n in doc_list})
        tracora_depts = []
        if any(dt == "Company" for dt, _ in doc_list):
            tracora_depts = frappe.get_all("Department", filters={"company": TEST_COMPANY}, pluck="name")

        for dt, name in reversed(doc_list):
            if dt == "Employee Checkin" and frappe.db.exists(dt, name):
                frappe.db.set_value("Employee Checkin", name, "attendance", None, update_modified=False)
            if dt == "Attendance" and frappe.db.exists(dt, name):
                frappe.db.set_value(
                    "Attendance",
                    name,
                    {"attendance_request": None, "custom_attendance_request": None, "leave_application": None},
                    update_modified=False,
                )
            if dt == "Attendance Request":
                for wa_name in frappe.get_all(
                    "Workflow Action",
                    filters={"reference_doctype": "Attendance Request", "reference_name": name},
                    pluck="name",
                ):
                    frappe.delete_doc("Workflow Action", wa_name, force=True, ignore_permissions=True)
        for dt, name in reversed(doc_list):
            if frappe.db.exists(dt, name):
                doc = frappe.get_doc(dt, name)
                if getattr(doc, "docstatus", 0) == 1:
                    doc.flags.ignore_permissions = True
                    try:
                        doc.cancel()
                    except Exception:
                        frappe.db.set_value(dt, name, "docstatus", 2, update_modified=False)
                frappe.delete_doc(dt, name, force=True, ignore_permissions=True)
        for td in tracora_depts:
            if frappe.db.table_exists("Tracora Department") and frappe.db.exists("Tracora Department", td):
                frappe.delete_doc("Tracora Department", td, force=True, ignore_permissions=True)
        cls._delete_audit_rows_for_names(names + tracora_depts)

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        before_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        before_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))
        cls._delete_docs_list(cls._class_created)

        # Clean Tracora mirror tables only if they exist and only for exact created names
        tracora_targets = [
            ("Tracora Employee", cls.emp),
            ("Tracora Company", TEST_COMPANY),
        ]
        tracora_names = []
        for t_dt, t_name in tracora_targets:
            if frappe.db.table_exists(t_dt) and frappe.db.exists(t_dt, t_name):
                frappe.delete_doc(t_dt, t_name, force=True, ignore_permissions=True)
                tracora_names.append(t_name)
        cls._delete_audit_rows_for_names(tracora_names)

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

        frappe.db.commit()
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        self._test_created = []

    def tearDown(self):
        before_deleted_comments = set(
            frappe.get_all("Comment", filters={"comment_type": "Deleted"}, pluck="name")
        )
        before_deleted_docs = set(frappe.get_all("Deleted Document", pluck="name"))
        self._delete_docs_list(self._test_created)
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
        frappe.db.commit()

    def _track(self, doctype, name):
        item = (doctype, name)
        if item not in self._test_created:
            self._test_created.append(item)

    def _track_attendance_for_date(self, att_date):
        for name in frappe.get_all(
            "Attendance",
            filters={"employee": self.emp, "attendance_date": att_date},
            pluck="name",
        ):
            self._track("Attendance", name)

    def test_I1_regularization_cancel_restores_half_day_and_clears_both_links(self):
        """I1: Real Half Day Attendance regularized via real Attendance Request (no ignore_validate), then cancelled."""
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "attendance_date": DATE_I1,
            "status": "Half Day",
            "half_day_status": "Absent",
            "shift": SHIFT_TYPE_NAME,
        }).insert(ignore_permissions=True)
        att.submit()
        self._track("Attendance", att.name)

        req = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": DATE_I1,
            "to_date": DATE_I1,
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "I1 real regularization flow",
        }).insert(ignore_permissions=True)
        req.submit()
        self._track("Attendance Request", req.name)

        att.reload()
        self.assertEqual(att.status, "Present")
        self.assertEqual(att.custom_attendance_request, req.name)
        self.assertEqual(att.attendance_request, req.name)

        req.reload()
        req.cancel()

        att.reload()
        self.assertEqual(att.docstatus, 1)
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertFalse(att.custom_attendance_request)
        self.assertFalse(att.attendance_request)

    def test_I2_regularization_cancel_preserves_leave_row_and_forced_stock_link_variant(self):
        """I2: Real leave Attendance row on Regularization date; plus FORCED stock attendance_request link variant."""
        # Variant 1: real Leave Application creates Attendance with leave_application set
        la1 = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "leave_type": LEAVE_TYPE_NAME,
            "leave_approver": "Administrator",
            "from_date": DATE_I2_A,
            "to_date": DATE_I2_A,
            "half_day": 1,
            "half_day_date": DATE_I2_A,
            "status": "Approved",
        }).insert(ignore_permissions=True)
        la1.submit()
        self._track("Leave Application", la1.name)
        self._track_attendance_for_date(DATE_I2_A)

        att1_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": DATE_I2_A, "docstatus": 1},
            "name",
        )
        self.assertTrue(att1_name)

        # FORCED: ignore_validate=True because stock AttendanceRequest.validate() blocks Regularization on an On Leave date.
        req1 = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": DATE_I2_A,
            "to_date": DATE_I2_A,
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "I2 real leave guard check",
        })
        req1.flags.ignore_permissions = True
        req1.flags.ignore_validate = True
        req1.insert()
        req1.submit()
        self._track("Attendance Request", req1.name)

        req1.reload()
        req1.cancel()

        att1 = frappe.get_doc("Attendance", att1_name)
        self.assertEqual(att1.docstatus, 1)
        self.assertEqual(att1.status, "Half Day")
        self.assertEqual(att1.leave_application, la1.name)

        # Variant 2 (FORCED): leave row also gets stock attendance_request = req2.name via frappe.db.set_value
        la2 = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "leave_type": LEAVE_TYPE_NAME,
            "leave_approver": "Administrator",
            "from_date": DATE_I2_B,
            "to_date": DATE_I2_B,
            "half_day": 1,
            "half_day_date": DATE_I2_B,
            "status": "Approved",
        }).insert(ignore_permissions=True)
        la2.submit()
        self._track("Leave Application", la2.name)
        self._track_attendance_for_date(DATE_I2_B)

        att2_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": DATE_I2_B, "docstatus": 1},
            "name",
        )
        self.assertTrue(att2_name)

        # FORCED: ignore_validate=True and forced attendance_request link on the leave row.
        req2 = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": DATE_I2_B,
            "to_date": DATE_I2_B,
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "I2 FORCED stock attendance_request link variant",
        })
        req2.flags.ignore_permissions = True
        req2.flags.ignore_validate = True
        req2.insert()
        req2.submit()
        self._track("Attendance Request", req2.name)

        # FORCED: set stock attendance_request link directly on the leave row
        frappe.db.set_value("Attendance", att2_name, "attendance_request", req2.name, update_modified=False)

        req2.reload()
        req2.cancel()

        att2 = frappe.get_doc("Attendance", att2_name)
        # Fixed behavior: cancelling a Regularization linked to a Leave row preserves the Leave row
        # and clears only the Attendance Request links instead of cancelling the Attendance.
        self.assertEqual(att2.docstatus, 1)
        self.assertEqual(att2.leave_application, la2.name)
        self.assertIsNone(att2.attendance_request)
        self.assertIsNone(att2.custom_attendance_request)

    def test_I3_regularization_no_existing_row_cancels_created_row(self):
        """I3: Regularization on date with no existing Attendance creates row via super(), and cancel sets docstatus=2."""
        self.assertFalse(
            frappe.db.exists("Attendance", {"employee": self.emp, "attendance_date": DATE_I3, "docstatus": ["!=", 2]})
        )

        req = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": DATE_I3,
            "to_date": DATE_I3,
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "I3 no existing row",
        }).insert(ignore_permissions=True)
        req.submit()
        self._track("Attendance Request", req.name)
        self._track_attendance_for_date(DATE_I3)

        created_att_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp, "attendance_date": DATE_I3, "docstatus": 1},
            "name",
        )
        self.assertTrue(created_att_name)

        req.reload()
        req.cancel()

        created_att = frappe.get_doc("Attendance", created_att_name)
        self.assertEqual(created_att.docstatus, 2)

    def test_I4_ignore_linked_doctypes_instance_and_desk_cancel_check(self):
        """I4: Approved Regularization with linked Attendance; before_cancel sets self.ignore_linked_doctypes."""
        from frappe.desk.form.linked_with import get_submitted_linked_docs
        from frappe.model.delete_doc import check_if_doc_is_linked

        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "attendance_date": DATE_I4,
            "status": "Half Day",
            "half_day_status": "Absent",
            "shift": SHIFT_TYPE_NAME,
        }).insert(ignore_permissions=True)
        att.submit()
        self._track("Attendance", att.name)

        req = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": DATE_I4,
            "to_date": DATE_I4,
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "I4 ignore_linked_doctypes check",
        }).insert(ignore_permissions=True)
        req.submit()
        self._track("Attendance Request", req.name)

        # Desk cancel path passes ignore_doctypes_on_cancel_all=["Attendance"]
        linked = get_submitted_linked_docs("Attendance Request", req.name, ignore_doctypes_on_cancel_all=["Attendance"])
        linked_doctypes = [d["doctype"] for d in linked.get("docs", [])]
        self.assertNotIn("Attendance", linked_doctypes)

        # Server-side delete_doc link check reads doc.get("ignore_linked_doctypes") (self.__dict__ only)
        req.reload()
        req.run_method("before_cancel")
        self.assertIn("Attendance", req.get("ignore_linked_doctypes") or ())
        check_if_doc_is_linked(req, method="Cancel")

        # Real cancel must not raise LinkExistsError
        req.reload()
        req.cancel()
        att.reload()
        self.assertEqual(att.docstatus, 1)
        self.assertEqual(att.status, "Half Day")

    def test_I5_FORCED_deadlock_on_middle_row_preserves_earlier_rows(self):
        """I5 (FORCED): Simulated deadlock + rollback on middle row must not lose earlier rows."""
        from unittest.mock import patch
        import hrms_custom.hrms_custom.utils.force_absent_missing_checkout as famc

        atts = []
        for d in DATES_I5:
            att = frappe.get_doc({
                "doctype": "Attendance",
                "employee": self.emp,
                "company": TEST_COMPANY,
                "attendance_date": d,
                "status": "Present",
                "shift": SHIFT_TYPE_NAME,
            }).insert(ignore_permissions=True)
            att.submit()
            self._track("Attendance", att.name)

            chk = frappe.get_doc({
                "doctype": "Employee Checkin",
                "employee": self.emp,
                "log_type": "OUT",
                "time": f"{d} 23:59:00",
                "custom_auto_closed": 1,
                "skip_auto_attendance": 1,
            }).insert(ignore_permissions=True)
            frappe.db.set_value("Employee Checkin", chk.name, "attendance", att.name, update_modified=False)
            self._track("Employee Checkin", chk.name)
            atts.append(att)

        # Commit fixtures so rollback in the simulated deadlock only affects uncommitted execute() writes
        frappe.db.commit()

        middle_name = atts[1].name
        orig_set_value = frappe.db.set_value
        calls = {"middle_attempts": 0}

        def flaky_set_value(dt, dn, *args, **kwargs):
            if dt == "Attendance" and dn == middle_name and calls["middle_attempts"] == 0:
                calls["middle_attempts"] += 1
                # FORCED: simulate MariaDB error 1213 rolling back the active transaction
                frappe.db.rollback()
                raise frappe.QueryDeadlockError("Simulated MariaDB 1213 deadlock")
            return orig_set_value(dt, dn, *args, **kwargs)

        with patch.object(frappe.db, "set_value", side_effect=flaky_set_value):
            famc.execute()

        frappe.db.commit()
        self.assertEqual(calls["middle_attempts"], 1)
        for att in atts:
            att.reload()
            self.assertEqual(att.status, "Half Day", f"Row {att.name} ({att.attendance_date}) lost Half Day status!")
            self.assertEqual(att.half_day_status, "Absent")
            self.assertEqual(att.leave_type, "Loss of Pay")
            self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)
            self.assertEqual(att.custom_absent_reason, famc.ABSENT_REASON)
            self.assertEqual(att.late_entry, 0)
            self.assertEqual(att.early_exit, 0)
            self.assertEqual(att.custom_late_lop_applied, 0)
            self.assertEqual(att.custom_late_grace_used, 0)

    def test_C1_missing_checkout_half_day_lop_regularize_then_cancel_restores_stage2_state(self):
        """C1: Real force_absent missing-checkout Half Day+LOP -> Regularization -> cancel restores Stage 2 state."""
        import hrms_custom.hrms_custom.utils.force_absent_missing_checkout as famc

        fields_to_dump = [
            "status",
            "half_day_status",
            "leave_type",
            "custom_absent_due_to_missing_checkout",
            "custom_absent_reason",
            "late_entry",
            "early_exit",
            "custom_late_lop_applied",
            "custom_late_grace_used",
            "custom_attendance_request",
            "attendance_request",
            "docstatus",
        ]

        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "attendance_date": DATE_C1,
            "status": "Present",
            "shift": SHIFT_TYPE_NAME,
        }).insert(ignore_permissions=True)
        att.submit()
        self._track("Attendance", att.name)

        chk = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "log_type": "OUT",
            "time": f"{DATE_C1} 23:59:00",
            "custom_auto_closed": 1,
            "skip_auto_attendance": 1,
        }).insert(ignore_permissions=True)
        frappe.db.set_value("Employee Checkin", chk.name, "attendance", att.name, update_modified=False)
        self._track("Employee Checkin", chk.name)
        frappe.db.commit()

        famc.execute()
        att.reload()
        snap = {f: att.get(f) for f in fields_to_dump}
        print("C1_MOMENT_1_AFTER_FORCE_ABSENT:", snap)

        req = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": DATE_C1,
            "to_date": DATE_C1,
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "C1 missing checkout regularize then cancel",
        }).insert(ignore_permissions=True)
        req.submit()
        self._track("Attendance Request", req.name)

        att.reload()
        after_submit = {f: att.get(f) for f in fields_to_dump}
        print("C1_MOMENT_2_AFTER_REGULARIZATION_SUBMIT:", after_submit)

        req.reload()
        req.cancel()

        att.reload()
        after_cancel = {f: att.get(f) for f in fields_to_dump}
        print("C1_MOMENT_3_AFTER_CANCEL:", after_cancel)

        self.assertEqual(att.status, snap["status"])
        self.assertEqual(att.half_day_status, snap["half_day_status"])
        self.assertEqual(att.leave_type, snap["leave_type"])
        self.assertEqual(att.custom_absent_due_to_missing_checkout, snap["custom_absent_due_to_missing_checkout"])
        self.assertEqual(att.custom_absent_reason, snap["custom_absent_reason"])
        self.assertEqual(att.late_entry, snap["late_entry"])
        self.assertEqual(att.early_exit, snap["early_exit"])
        self.assertEqual(att.custom_late_lop_applied, snap["custom_late_lop_applied"])
        self.assertEqual(att.custom_late_grace_used, snap["custom_late_grace_used"])
        self.assertFalse(att.custom_attendance_request)
        self.assertFalse(att.attendance_request)

    def test_C2_non_flagged_hours_half_day_restore_unchanged(self):
        """C2: Non-flagged hours-based Half Day restore behavior remains Half Day without LOP."""
        att = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "attendance_date": DATE_C2,
            "status": "Half Day",
            "half_day_status": "Absent",
            "shift": SHIFT_TYPE_NAME,
        }).insert(ignore_permissions=True)
        att.submit()
        self._track("Attendance", att.name)

        req = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp,
            "company": TEST_COMPANY,
            "from_date": DATE_C2,
            "to_date": DATE_C2,
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "C2 non-flagged half day",
        }).insert(ignore_permissions=True)
        req.submit()
        self._track("Attendance Request", req.name)

        req.reload()
        req.cancel()

        att.reload()
        self.assertEqual(att.docstatus, 1)
        self.assertEqual(att.status, "Half Day")
        self.assertEqual(att.half_day_status, "Absent")
        self.assertIsNone(att.leave_type)
        self.assertFalse(att.custom_attendance_request)
        self.assertFalse(att.attendance_request)
