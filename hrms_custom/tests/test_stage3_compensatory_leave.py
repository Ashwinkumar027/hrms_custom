import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, get_datetime, getdate, now_datetime
from datetime import timedelta

TEST_COMPANY = "_Test CompOff Co"
TEST_ABBR = "_TCC"
TEST_HL = "_Test CompOff HL"
TEST_HL_NEXT = "_Test CompOff HL Next"
TEST_OPT_HL = "_Test CompOff Opt HL"
TEST_SHIFT = "_Test CompOff Shift"
TEST_SHIFT_HL = "_Test CompOff Shift HL"


def _ensure_leave_type(name, is_lwp=0, is_compensatory=0):
    if not frappe.db.exists("Leave Type", name):
        frappe.get_doc({
            "doctype": "Leave Type",
            "leave_type_name": name,
            "is_lwp": is_lwp,
            "is_compensatory": is_compensatory,
            "max_leaves_allowed": 30,
        }).insert(ignore_permissions=True)
    else:
        frappe.db.set_value("Leave Type", name, {"is_lwp": is_lwp, "is_compensatory": is_compensatory})


def _ensure_user(email, first_name, roles):
    if not frappe.db.exists("User", email):
        u = frappe.get_doc({
            "doctype": "User",
            "email": email,
            "first_name": first_name,
            "enabled": 1,
            "send_welcome_email": 0,
            "roles": [{"role": r} for r in roles],
        })
        u.insert(ignore_permissions=True)
    else:
        u = frappe.get_doc("User", email)
        existing = {r.role for r in u.roles}
        for r in roles:
            if r not in existing:
                u.append("roles", {"role": r})
        u.save(ignore_permissions=True)
    return email


def _ensure_employee(emp_id, emp_name, user_id, holiday_list, leave_approver=None, reports_to=None):
    existing = frappe.db.get_value("Employee", {"user_id": user_id}, "name") or (emp_id if frappe.db.exists("Employee", emp_id) else None)
    if existing:
        frappe.db.set_value("Employee", existing, {
            "user_id": user_id,
            "holiday_list": holiday_list,
            "leave_approver": leave_approver,
            "reports_to": reports_to,
            "status": "Active",
            "company": TEST_COMPANY,
            "default_shift": TEST_SHIFT,
        })
        return existing
    doc = frappe.get_doc({
        "doctype": "Employee",
        "employee": emp_id,
        "employee_number": emp_id,
        "first_name": emp_name,
        "employee_name": emp_name,
        "gender": "Male",
        "date_of_birth": "1992-05-01",
        "date_of_joining": "2025-01-01",
        "company": TEST_COMPANY,
        "status": "Active",
        "user_id": user_id,
        "holiday_list": holiday_list,
        "leave_approver": leave_approver,
        "reports_to": reports_to,
        "default_shift": TEST_SHIFT,
        "custom_roles_responsibilities": "Testing",
        "ctc": 500000,
    })
    doc.flags.ignore_mandatory = True
    doc.insert(ignore_permissions=True)
    return doc.name


class TestStage3CompensatoryLeave(IntegrationTestCase):
    """Phase B tests for Compensatory Leave Request hardening, lifecycle, and Mobile PWA APIs."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")

        _ensure_leave_type("Compensatory Off", is_lwp=0, is_compensatory=1)
        _ensure_leave_type("Loss of Pay", is_lwp=1, is_compensatory=0)

        if not frappe.db.exists("Company", TEST_COMPANY):
            frappe.get_doc({
                "doctype": "Company",
                "company_name": TEST_COMPANY,
                "abbr": TEST_ABBR,
                "default_currency": "INR",
                "country": "India",
            }).insert(ignore_permissions=True)

        # Holiday list 1: 2026-03-26 to 2027-03-25 (Sundays = Weekly Off, 2026-06-07, 2026-06-14, 2027-03-24 = Holiday)
        if not frappe.db.exists("Holiday List", TEST_HL):
            holidays = []
            d = getdate("2026-03-26")
            end = getdate("2027-03-25")
            while d <= end:
                if d.weekday() == 6:
                    holidays.append({"holiday_date": str(d), "description": "Sunday", "weekly_off": 1})
                d += timedelta(days=1)
            # Add explicit weekday holiday on 2027-03-24 (penultimate day of Leave Period)
            holidays.append({"holiday_date": "2027-03-24", "description": "Special Holiday", "weekly_off": 0})
            frappe.get_doc({
                "doctype": "Holiday List",
                "holiday_list_name": TEST_HL,
                "from_date": "2026-03-26",
                "to_date": "2027-03-25",
                "country": "India",
                "holidays": holidays,
            }).insert(ignore_permissions=True)

        # Holiday list 2: next year 2027-03-26 to 2028-03-25 (includes 2027-04-04 Sunday)
        if not frappe.db.exists("Holiday List", TEST_HL_NEXT):
            holidays2 = []
            d = getdate("2027-03-26")
            end = getdate("2028-03-25")
            while d <= end:
                if d.weekday() == 6:
                    holidays2.append({"holiday_date": str(d), "description": "Sunday", "weekly_off": 1})
                d += timedelta(days=1)
            frappe.get_doc({
                "doctype": "Holiday List",
                "holiday_list_name": TEST_HL_NEXT,
                "from_date": "2027-03-26",
                "to_date": "2028-03-25",
                "country": "India",
                "holidays": holidays2,
            }).insert(ignore_permissions=True)

        # Optional Holiday list (2026-12-02)
        if not frappe.db.exists("Holiday List", TEST_OPT_HL):
            frappe.get_doc({
                "doctype": "Holiday List",
                "holiday_list_name": TEST_OPT_HL,
                "from_date": "2026-03-26",
                "to_date": "2027-03-25",
                "country": "India",
                "holidays": [
                    {"holiday_date": "2026-12-02", "description": "Optional Festival", "weekly_off": 0},
                ],
            }).insert(ignore_permissions=True)
        else:
            hl_opt = frappe.get_doc("Holiday List", TEST_OPT_HL)
            if not any(str(h.holiday_date) == "2026-12-02" for h in hl_opt.holidays):
                hl_opt.append("holidays", {"holiday_date": "2026-12-02", "description": "Optional Festival", "weekly_off": 0})
                hl_opt.save(ignore_permissions=True)
        if frappe.db.has_column("Holiday List", "custom_is_optional"):
            frappe.db.set_value("Holiday List", TEST_OPT_HL, "custom_is_optional", 1)

        # Shift-specific Holiday List (2026-12-03)
        if not frappe.db.exists("Holiday List", TEST_SHIFT_HL):
            frappe.get_doc({
                "doctype": "Holiday List",
                "holiday_list_name": TEST_SHIFT_HL,
                "from_date": "2026-03-26",
                "to_date": "2027-03-25",
                "country": "India",
                "holidays": [
                    {"holiday_date": "2026-12-03", "description": "Shift Holiday", "weekly_off": 0},
                ],
            }).insert(ignore_permissions=True)
        else:
            hl_sh = frappe.get_doc("Holiday List", TEST_SHIFT_HL)
            if not any(str(h.holiday_date) == "2026-12-03" for h in hl_sh.holidays):
                hl_sh.append("holidays", {"holiday_date": "2026-12-03", "description": "Shift Holiday", "weekly_off": 0})
                hl_sh.save(ignore_permissions=True)

        frappe.db.set_value("Company", TEST_COMPANY, "default_holiday_list", TEST_HL)

        # Leave Period: 2026-03-26 to 2027-03-25
        if not frappe.db.exists("Leave Period", {"company": TEST_COMPANY, "from_date": "2026-03-26"}):
            frappe.get_doc({
                "doctype": "Leave Period",
                "from_date": "2026-03-26",
                "to_date": "2027-03-25",
                "company": TEST_COMPANY,
                "is_active": 1,
                "optional_holiday_list": TEST_OPT_HL,
            }).insert(ignore_permissions=True)

        if not frappe.db.exists("Shift Type", TEST_SHIFT):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": TEST_SHIFT,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "working_hours_threshold_for_half_day": 8.0,
                "working_hours_threshold_for_absent": 4.0,
                "holiday_list": TEST_HL,
            }).insert(ignore_permissions=True)

        cls.emp_user = _ensure_user("compoff_emp@example.com", "CompOff Emp", ["Employee"])
        cls.mgr_user = _ensure_user("compoff_mgr@example.com", "CompOff Mgr", ["Employee", "Leave Approver"])
        cls.hr_user = _ensure_user("compoff_hr@example.com", "CompOff HR", ["Employee", "HR Manager"])

        cls.mgr_emp = _ensure_employee("_TCO_MGR", "CompOff Mgr", cls.mgr_user, TEST_HL)
        cls.emp_id = _ensure_employee("_TCO_EMP", "CompOff Emp", cls.emp_user, TEST_HL, leave_approver=cls.mgr_user, reports_to=cls.mgr_emp)

        # Ensure self-only Employee User Permission on mgr_user (reproduces real production setup!)
        if not frappe.db.exists("User Permission", {"user": cls.mgr_user, "allow": "Employee", "for_value": cls.mgr_emp}):
            frappe.get_doc({
                "doctype": "User Permission",
                "user": cls.mgr_user,
                "allow": "Employee",
                "for_value": cls.mgr_emp,
                "apply_to_all_doctypes": 1,
            }).insert(ignore_permissions=True)

        # Clean up any leftover records for cls.emp_id from prior aborted runs
        for dt in ("Compensatory Leave Request", "Leave Allocation", "Leave Ledger Entry", "Attendance", "Employee Checkin", "Shift Assignment"):
            frappe.db.delete(dt, {"employee": cls.emp_id})
        frappe.db.delete("PWA Notification", {"to_user": ["in", [cls.emp_user, cls.mgr_user]]})

        frappe.db.commit()

    def tearDown(self):
        frappe.db.rollback()
        frappe.set_user("Administrator")
        super().tearDown()

    def _make_att(self, att_date, status="Present", working_hours=9.0, **kwargs):
        doc = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp_id,
            "company": TEST_COMPANY,
            "attendance_date": str(att_date),
            "status": status,
            "shift": kwargs.pop("shift", TEST_SHIFT),
            "working_hours": working_hours,
            **kwargs,
        })
        doc.flags.ignore_validate = True
        doc.insert(ignore_permissions=True)
        doc.submit()
        return doc

    def _make_checkin(self, log_type, dt_str, shift=TEST_SHIFT, auto_closed=0):
        doc = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp_id,
            "log_type": log_type,
            "time": get_datetime(dt_str),
            "shift": shift,
            "latitude": 13.0827,
            "longitude": 80.2707,
            "custom_auto_closed": auto_closed,
        })
        doc.flags.ignore_validate = True
        doc.insert(ignore_permissions=True)
        return doc

    def test_01_leave_approver_sees_subordinate_compoff_despite_user_permission(self):
        from hrms_custom.api.compensatory_leave import get_team_compensatory_leave_requests
        self._make_att("2026-11-29", status="Present", working_hours=9.0)

        frappe.set_user(self.emp_user)
        clr = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-11-29",
            "work_end_date": "2026-11-29",
            "reason": "Sunday release",
        })
        clr.insert()

        frappe.set_user(self.mgr_user)
        visible = frappe.get_list("Compensatory Leave Request", filters={"name": clr.name}, pluck="name")
        self.assertIn(clr.name, visible)
        team_res = get_team_compensatory_leave_requests()
        self.assertTrue(any(r["name"] == clr.name for r in team_res))

        # Verify NULL custom_status drafts still appear in Team Requests
        frappe.db.set_value("Compensatory Leave Request", clr.name, "custom_status", None, update_modified=False)
        team_res_null = get_team_compensatory_leave_requests()
        self.assertTrue(any(r["name"] == clr.name for r in team_res_null))

    def test_02_holiday_as_of_work_date_shift_holiday_and_optional_holiday_blocked(self):
        # Optional holiday (2026-12-02) must be blocked
        self._make_att("2026-12-02", status="Present", working_hours=9.0)
        clr_opt = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-12-02",
            "work_end_date": "2026-12-02",
            "reason": "Optional holiday work",
        })
        with self.assertRaises(frappe.ValidationError):
            clr_opt.insert(ignore_permissions=True)

        # Shift-specific holiday list (2026-12-03) via Shift Assignment must be allowed
        shift_opt = "CompOff Shift Custom HL"
        if not frappe.db.exists("Shift Type", shift_opt):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": shift_opt,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "working_hours_threshold_for_half_day": 8.0,
                "working_hours_threshold_for_absent": 4.0,
                "holiday_list": TEST_SHIFT_HL,
            }).insert(ignore_permissions=True)
        sa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": self.emp_id,
            "shift_type": shift_opt,
            "start_date": "2026-12-03",
            "end_date": "2026-12-03",
            "status": "Active",
        })
        sa.flags.ignore_validate = True
        sa.insert(ignore_permissions=True)
        sa.submit()
        self._make_att("2026-12-03", status="Present", working_hours=9.0, shift=shift_opt)
        clr_shift = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-12-03",
            "work_end_date": "2026-12-03",
            "reason": "Shift holiday work",
        })
        clr_shift.insert(ignore_permissions=True)
        self.assertTrue(clr_shift.name)

    def test_03_worked_hours_wfh_missing_checkout_and_same_day_punches(self):
        # 1) Work From Home blocked
        self._make_att("2026-11-29", status="Work From Home", working_hours=9.0)
        with self.assertRaises(frappe.ValidationError):
            frappe.get_doc({
                "doctype": "Compensatory Leave Request",
                "employee": self.emp_id,
                "leave_type": "Compensatory Off",
                "work_from_date": "2026-11-29",
                "work_end_date": "2026-11-29",
                "reason": "WFH on Sunday",
            }).insert(ignore_permissions=True)

        # 2) Unregularized Missing Checkout blocked
        self._make_att("2026-12-06", status="Present", working_hours=5.0, custom_absent_due_to_missing_checkout=1)
        with self.assertRaises(frappe.ValidationError):
            frappe.get_doc({
                "doctype": "Compensatory Leave Request",
                "employee": self.emp_id,
                "leave_type": "Compensatory Off",
                "work_from_date": "2026-12-06",
                "work_end_date": "2026-12-06",
                "reason": "Missing checkout Sunday",
            }).insert(ignore_permissions=True)

        # 3) Short hours (< 4h absent threshold) blocked
        self._make_att("2026-06-21", status="Absent", working_hours=2.0)
        with self.assertRaises(frappe.ValidationError):
            frappe.get_doc({
                "doctype": "Compensatory Leave Request",
                "employee": self.emp_id,
                "leave_type": "Compensatory Off",
                "work_from_date": "2026-06-21",
                "work_end_date": "2026-06-21",
                "reason": "Short hours",
            }).insert(ignore_permissions=True)

        # 4) Same-day valid punches (09:00 IN, 18:00 OUT) BEFORE Attendance exists -> Draft allowed, approval ensures Attendance
        # Use 2026-12-06 (clear existing att first or use 2026-11-29? Use 2026-11-29? No, 2026-12-06 had att; delete it first!)
        frappe.db.sql("DELETE FROM `tabAttendance` WHERE employee=%s AND attendance_date='2026-12-06'", self.emp_id)
        self._make_checkin("IN", "2026-12-06 09:00:00")
        self._make_checkin("OUT", "2026-12-06 18:00:00")
        clr_punch = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-12-06",
            "work_end_date": "2026-12-06",
            "reason": "Worked Sunday before auto attendance",
        })
        clr_punch.insert(ignore_permissions=True)
        clr_punch.submit()
        att_exists = frappe.db.exists("Attendance", {"employee": self.emp_id, "attendance_date": "2026-12-06", "docstatus": 1})
        self.assertTrue(att_exists)

    def test_04_out_of_order_and_penultimate_day_leave_allocation(self):
        from unittest.mock import patch
        # Approve 2026-06-14 FIRST, then 2026-06-07 (out of order), then 2027-03-24 (penultimate day of 26 Mar - 25 Mar cycle)
        frappe.set_user(self.hr_user)
        with patch("hrms_custom.overrides.compensatory_leave_request.nowdate", return_value="2027-03-25"), \
             patch("hrms.hr.utils.nowdate", return_value="2027-03-25"):
            for d in ("2026-06-14", "2026-06-07", "2027-03-24"):
                self._make_att(d, status="Present", working_hours=9.0)
                clr = frappe.get_doc({
                    "doctype": "Compensatory Leave Request",
                    "employee": self.emp_id,
                    "leave_type": "Compensatory Off",
                    "work_from_date": d,
                    "work_end_date": d,
                    "reason": f"Work on {d}",
                })
                clr.insert(ignore_permissions=True)
                clr.submit()
                self.assertEqual(clr.docstatus, 1)

        allocs = frappe.get_all(
            "Leave Allocation",
            filters={"employee": self.emp_id, "leave_type": "Compensatory Off", "docstatus": 1},
            fields=["name", "total_leaves_allocated", "from_date", "to_date"],
        )
        self.assertEqual(len(allocs), 1)
        self.assertEqual(allocs[0].total_leaves_allocated, 3.0)

    def test_05_non_destructive_reject_and_withdraw_allow_reapply(self):
        from hrms_custom.api.compensatory_leave import reject_compensatory_leave_request, cancel_compensatory_leave_request
        self._make_att("2026-11-29", status="Present", working_hours=9.0)

        frappe.set_user(self.emp_user)
        clr1 = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-11-29",
            "work_end_date": "2026-11-29",
            "reason": "Attempt 1",
        })
        clr1.insert()

        frappe.set_user(self.mgr_user)
        reject_compensatory_leave_request(clr1.name, reason="Insufficient proof")
        clr1.reload()
        self.assertEqual(clr1.custom_status, "Rejected")
        self.assertEqual(clr1.custom_rejection_reason, "Insufficient proof")

        # Employee can re-apply on same date after rejection
        frappe.set_user(self.emp_user)
        clr2 = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-11-29",
            "work_end_date": "2026-11-29",
            "reason": "Attempt 2",
        })
        clr2.insert()
        cancel_compensatory_leave_request(clr2.name)
        clr2.reload()
        self.assertEqual(clr2.custom_status, "Cancelled")

    def test_06_toctou_modified_guard_and_self_approval_blocked(self):
        from hrms_custom.api.compensatory_leave import approve_compensatory_leave_request
        self._make_att("2026-11-29", status="Present", working_hours=9.0)

        frappe.set_user(self.emp_user)
        clr = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-11-29",
            "work_end_date": "2026-11-29",
            "reason": "TOCTOU test",
        })
        clr.insert()

        frappe.set_user(self.mgr_user)
        with self.assertRaises(frappe.ValidationError):
            approve_compensatory_leave_request(clr.name, expected_modified="1999-01-01 00:00:00")

        # Self-approval blocked
        frappe.set_user(self.emp_user)
        with self.assertRaises(frappe.PermissionError):
            approve_compensatory_leave_request(clr.name)

    def test_07_payroll_lock_blocks_employee_allows_hr_and_approver_on_pending(self):
        from hrms_custom.hrms_custom.utils.attendance_lock import _get_lock_threshold
        from hrms_custom.api.compensatory_leave import approve_compensatory_leave_request

        threshold = _get_lock_threshold()
        if not threshold:
            return
        # Find a Sunday <= threshold
        d = threshold
        while d.weekday() != 6:
            d = add_days(d, -1)
        self._make_att(d, status="Present", working_hours=9.0)

        frappe.set_user(self.emp_user)
        with self.assertRaises(frappe.ValidationError):
            frappe.get_doc({
                "doctype": "Compensatory Leave Request",
                "employee": self.emp_id,
                "leave_type": "Compensatory Off",
                "work_from_date": str(d),
                "work_end_date": str(d),
                "reason": "Locked cycle",
            }).insert()

        # HR Manager can insert in locked cycle, and Leave Approver can approve existing pending request
        frappe.set_user(self.hr_user)
        clr = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": str(d),
            "work_end_date": str(d),
            "reason": "HR created in locked cycle",
        })
        clr.insert()
        frappe.set_user(self.mgr_user)
        approve_compensatory_leave_request(clr.name, expected_modified=str(clr.modified))
        clr.reload()
        self.assertEqual(clr.docstatus, 1)

    def test_08_holiday_missing_checkout_no_lop_charge_still_blocks_compoff(self):
        from hrms_custom.hrms_custom.utils.force_absent_missing_checkout import _force_absent
        att = self._make_att("2026-11-29", status="Present", working_hours=5.0)
        self._make_checkin("IN", "2026-11-29 09:00:00")
        self._make_checkin("OUT", "2026-11-29 23:00:00", auto_closed=1)

        try:
            _force_absent(att)
            att.reload()
            self.assertEqual(att.custom_absent_due_to_missing_checkout, 1)
            self.assertNotEqual(att.leave_type, "Loss of Pay")
            self.assertEqual(att.status, "Present")

            with self.assertRaises(frappe.ValidationError):
                frappe.get_doc({
                    "doctype": "Compensatory Leave Request",
                    "employee": self.emp_id,
                    "leave_type": "Compensatory Off",
                    "work_from_date": "2026-11-29",
                    "work_end_date": "2026-11-29",
                    "reason": "Holiday missing checkout",
                }).insert(ignore_permissions=True)
        finally:
            frappe.db.delete("Attendance", {"name": att.name})
            frappe.db.delete("Employee Checkin", {"employee": self.emp_id})
            frappe.db.commit()

    def test_09_attendance_cancel_blocked_when_approved_compoff_exists(self):
        att = self._make_att("2026-11-29", status="Present", working_hours=9.0)
        clr = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-11-29",
            "work_end_date": "2026-11-29",
            "reason": "Approved Sunday",
        })
        clr.insert(ignore_permissions=True)
        clr.submit()

        att_fresh = frappe.get_doc("Attendance", att.name)
        with self.assertRaises(frappe.ValidationError):
            att_fresh.cancel()

    def test_10_notifications_created_on_submit_approve_and_reject(self):
        from hrms_custom.api.compensatory_leave import approve_compensatory_leave_request, reject_compensatory_leave_request
        self._make_att("2026-11-29", status="Present", working_hours=9.0)
        self._make_att("2026-12-06", status="Present", working_hours=9.0)

        frappe.set_user(self.emp_user)
        clr1 = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-11-29",
            "work_end_date": "2026-11-29",
            "reason": "Notify approve",
        })
        clr1.insert()
        self.assertTrue(frappe.db.exists("PWA Notification", {"to_user": self.mgr_user, "reference_document_name": clr1.name}))

        frappe.set_user(self.mgr_user)
        approve_compensatory_leave_request(clr1.name)
        self.assertTrue(frappe.db.exists("PWA Notification", {"to_user": self.emp_user, "reference_document_name": clr1.name}))

        frappe.set_user(self.emp_user)
        clr2 = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-12-06",
            "work_end_date": "2026-12-06",
            "reason": "Notify reject",
        })
        clr2.insert()

        frappe.set_user(self.mgr_user)
        reject_compensatory_leave_request(clr2.name, reason="Not approved")
        self.assertTrue(frappe.db.exists("PWA Notification", {"to_user": self.emp_user, "reference_document_name": clr2.name}))

    def test_11_night_shift_punches_before_attendance_allow_compoff(self):
        night_shift = "CompOff Night Shift"
        if not frappe.db.exists("Shift Type", night_shift):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": night_shift,
                "start_time": "22:00:00",
                "end_time": "06:00:00",
                "begin_check_in_before_shift_start_time": 60,
                "allow_check_out_after_shift_end_time": 120,
                "working_hours_threshold_for_half_day": 8.0,
                "working_hours_threshold_for_absent": 4.0,
                "holiday_list": TEST_HL,
            }).insert(ignore_permissions=True)
        sa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": self.emp_id,
            "shift_type": night_shift,
            "start_date": "2026-11-29",
            "end_date": "2026-11-30",
            "status": "Active",
        })
        sa.flags.ignore_validate = True
        sa.insert(ignore_permissions=True)
        sa.submit()

        self._make_checkin("IN", "2026-11-29 22:00:00", shift=night_shift)
        self._make_checkin("OUT", "2026-11-30 06:00:00", shift=night_shift)

        clr = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp_id,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-11-29",
            "work_end_date": "2026-11-29",
            "reason": "Sunday night shift before auto attendance",
        })
        clr.insert(ignore_permissions=True)
        clr.submit()
        self.assertEqual(clr.docstatus, 1)
        self.assertTrue(frappe.db.exists("Attendance", {"employee": self.emp_id, "attendance_date": "2026-11-29", "docstatus": 1}))
