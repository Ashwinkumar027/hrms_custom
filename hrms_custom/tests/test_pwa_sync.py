import json
from datetime import datetime, timedelta

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, get_datetime, getdate, today

TEST_COMPANY = "_Test PWA Sync Co"
TEST_ABBR = "_TPS"
TEST_HL = "_Test PWA Sync HL"
TEST_SHIFT_GRACE = "_Test PWA Grace Shift"
TEST_SHIFT_NO_LATE = "_Test PWA NoLate Shift"
TEST_LEAVE_TYPE = "_Test PWA Casual"
TEST_LWP_TYPE = "_Test PWA LWP"
TEST_COMPOFF_TYPE = "_Test PWA CompOff"


def _ensure_company():
    if not frappe.db.exists("Company", TEST_COMPANY):
        frappe.get_doc({
            "doctype": "Company",
            "company_name": TEST_COMPANY,
            "abbr": TEST_ABBR,
            "default_currency": "INR",
            "country": "India",
        }).insert(ignore_permissions=True)


def _ensure_holiday_list(year_start="2026-01-01", year_end="2027-12-31"):
    if not frappe.db.exists("Holiday List", TEST_HL):
        frappe.get_doc({
            "doctype": "Holiday List",
            "holiday_list_name": TEST_HL,
            "from_date": year_start,
            "to_date": year_end,
            "holidays": [
                {"holiday_date": "2026-12-06", "description": "Sunday WO", "weekly_off": 1},
                {"holiday_date": "2026-12-13", "description": "Sunday Future WO", "weekly_off": 1},
            ],
        }).insert(ignore_permissions=True)
    else:
        hl = frappe.get_doc("Holiday List", TEST_HL)
        existing_dates = {str(h.holiday_date) for h in hl.holidays}
        changed = False
        for d_str, desc in (("2026-12-06", "Sunday WO"), ("2026-12-13", "Sunday Future WO")):
            if d_str not in existing_dates:
                hl.append("holidays", {"holiday_date": d_str, "description": desc, "weekly_off": 1})
                changed = True
        if changed:
            hl.save(ignore_permissions=True)
    frappe.db.set_value("Company", TEST_COMPANY, "default_holiday_list", TEST_HL)
    if frappe.db.exists("DocType", "Holiday List Assignment"):
        existing_hla = frappe.db.get_value(
            "Holiday List Assignment",
            {"applicable_for": "Company", "assigned_to": TEST_COMPANY, "docstatus": 1},
            "name",
        )
        if not existing_hla:
            hla = frappe.get_doc({
                "doctype": "Holiday List Assignment",
                "applicable_for": "Company",
                "assigned_to": TEST_COMPANY,
                "holiday_list": TEST_HL,
                "from_date": year_start,
            })
            hla.flags.ignore_mandatory = True
            hla.insert(ignore_permissions=True)
            hla.submit()


def _ensure_shift_type(name, enable_late=1, grace_period=15, grace_days=2, lop_limit=30):
    fields = {
        "start_time": "09:00:00",
        "end_time": "18:00:00",
        "enable_late_entry_marking": enable_late,
        "late_entry_grace_period": grace_period,
        "custom_late_entry_grace_days": grace_days,
        "custom_late_entry_grace_day_time_limit": lop_limit,
        "working_hours_threshold_for_half_day": 8.0,
        "working_hours_threshold_for_absent": 4.0,
    }
    if not frappe.db.exists("Shift Type", name):
        doc = frappe.get_doc({"doctype": "Shift Type", "__newname": name, "name": name, **fields})
        doc.flags.ignore_mandatory = True
        doc.insert(ignore_permissions=True)
    else:
        frappe.db.set_value("Shift Type", name, fields)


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


def _ensure_attendance_reason(name, rtype="Permission"):
    if frappe.db.exists("DocType", "Attendance Reason") and not frappe.db.exists("Attendance Reason", name):
        frappe.get_doc({
            "doctype": "Attendance Reason",
            "reason_name": name,
            "attendance_reason_type": rtype,
            "is_active": 1,
        }).insert(ignore_permissions=True)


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


def _ensure_employee(emp_id, emp_name, user_id, reports_to=None, leave_approver=None, shift=TEST_SHIFT_GRACE):
    existing = frappe.db.get_value("Employee", {"user_id": user_id}, "name") or (emp_id if frappe.db.exists("Employee", emp_id) else None)
    vals = {
        "user_id": user_id,
        "holiday_list": TEST_HL,
        "leave_approver": leave_approver,
        "reports_to": reports_to,
        "status": "Active",
        "company": TEST_COMPANY,
        "default_shift": shift,
    }
    if existing:
        frappe.db.set_value("Employee", existing, vals)
        return existing
    doc = frappe.get_doc({
        "doctype": "Employee",
        "employee": emp_id,
        "employee_number": emp_id,
        "first_name": emp_name,
        "employee_name": emp_name,
        "gender": "Male",
        "date_of_birth": "1993-04-01",
        "date_of_joining": "2025-01-01",
        "custom_roles_responsibilities": "QA",
        "ctc": 500000,
        **vals,
    })
    doc.flags.ignore_mandatory = True
    doc.insert(ignore_permissions=True)
    return doc.name


def _ensure_shift_assignment(employee, shift_type, start_date="2026-01-01"):
    existing = frappe.db.get_value(
        "Shift Assignment",
        {"employee": employee, "shift_type": shift_type, "docstatus": 1, "status": "Active"},
        "name",
    )
    if existing:
        return existing
    doc = frappe.get_doc({
        "doctype": "Shift Assignment",
        "employee": employee,
        "shift_type": shift_type,
        "company": TEST_COMPANY,
        "start_date": start_date,
        "status": "Active",
    })
    doc.insert(ignore_permissions=True)
    doc.submit()
    return doc.name


def _ensure_leave_allocation(employee, leave_type, from_date, to_date, count=10):
    existing = frappe.db.get_value(
        "Leave Allocation",
        {"employee": employee, "leave_type": leave_type, "docstatus": 1, "from_date": from_date},
        "name",
    )
    if existing:
        return existing
    doc = frappe.get_doc({
        "doctype": "Leave Allocation",
        "employee": employee,
        "leave_type": leave_type,
        "from_date": from_date,
        "to_date": to_date,
        "new_leaves_allocated": count,
    })
    doc.insert(ignore_permissions=True)
    doc.submit()
    return doc.name


class TestPwaSyncAndOverhaul(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        _ensure_company()
        _ensure_holiday_list()
        _ensure_shift_type(TEST_SHIFT_GRACE, enable_late=1, grace_period=15, grace_days=2, lop_limit=30)
        _ensure_shift_type(TEST_SHIFT_NO_LATE, enable_late=0, grace_period=0, grace_days=0, lop_limit=0)
        _ensure_leave_type(TEST_LEAVE_TYPE, is_lwp=0, is_compensatory=0)
        _ensure_leave_type(TEST_LWP_TYPE, is_lwp=1, is_compensatory=0)
        _ensure_leave_type(TEST_COMPOFF_TYPE, is_lwp=0, is_compensatory=1)
        _ensure_attendance_reason("Late In", "Permission")
        _ensure_attendance_reason("Early Out", "Permission")

        cls.mgr_user = _ensure_user("_test_pwa_mgr@example.com", "PWA Manager", ["Employee", "Leave Approver"])
        cls.lead_user = _ensure_user("_test_pwa_lead@example.com", "PWA Lead", ["Employee", "Leave Approver"])
        cls.emp_user = _ensure_user("_test_pwa_emp@example.com", "PWA Emp", ["Employee"])
        cls.other_user = _ensure_user("_test_pwa_other@example.com", "PWA Other", ["Employee"])

        cls.other_approver = _ensure_user("_test_pwa_other_app@example.com", "Other Approver", ["Employee", "Leave Approver"])
        cls.mgr_emp = _ensure_employee("_Test PWA Mgr", "PWA Manager", cls.mgr_user, reports_to=None, leave_approver=None)
        cls.lead_emp = _ensure_employee("_Test PWA Lead", "PWA Lead", cls.lead_user, reports_to=cls.mgr_emp, leave_approver=cls.mgr_user)
        cls.emp_emp = _ensure_employee("_Test PWA Emp", "PWA Emp", cls.emp_user, reports_to=cls.lead_emp, leave_approver=cls.lead_user)
        cls.other_emp = _ensure_employee("_Test PWA Other", "PWA Other", cls.other_user, reports_to=None, leave_approver=cls.other_approver)

        # Clean up any leftover test docs
        for emp_id in (cls.mgr_emp, cls.lead_emp, cls.emp_emp, cls.other_emp):
            for dt in ("Attendance", "Employee Checkin", "Leave Application", "Attendance Request", "Shift Assignment"):
                frappe.db.delete(dt, {"employee": emp_id})

        _ensure_leave_allocation(cls.lead_emp, TEST_LEAVE_TYPE, "2026-01-01", "2027-12-31", count=6)
        _ensure_leave_allocation(cls.emp_emp, TEST_LEAVE_TYPE, "2026-01-01", "2027-12-31", count=5)
        frappe.db.commit()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()

    def test_webmanifest_returns_raw_aionion_hr_manifest(self):
        from hrms_custom.api.pwa_sync import get_webmanifest

        frappe.set_user("Guest")
        resp = get_webmanifest()
        self.assertEqual(resp.mimetype, "application/manifest+json")
        self.assertEqual(resp.headers.get("Cache-Control"), "no-cache")
        payload = json.loads(resp.get_data(as_text=True))
        self.assertEqual(payload["name"], "Aionion HR")
        self.assertEqual(payload["short_name"], "Aionion HR")
        self.assertEqual(payload["start_url"], "/hrms")
        self.assertEqual(payload["scope"], "/")
        self.assertTrue(len(payload["icons"]) >= 2)

    def test_sync_stamp_updates_for_subordinate_and_ignores_unrelated(self):
        from hrms_custom.api.pwa_sync import get_pwa_sync_stamp

        frappe.set_user("Administrator")
        _ensure_shift_assignment(self.mgr_emp, TEST_SHIFT_GRACE, start_date="2026-01-01")

        frappe.set_user(self.mgr_user)
        base_stamp = get_pwa_sync_stamp()["stamp"]

        # Unrelated employee creates leave -> manager stamp must NOT change
        frappe.set_user("Administrator")
        other_la = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.other_emp,
            "leave_type": TEST_LWP_TYPE,
            "from_date": "2026-12-22",
            "to_date": "2026-12-22",
            "leave_approver": self.other_approver,
            "status": "Open",
            "description": "Unrelated",
        })
        other_la.insert(ignore_permissions=True)

        frappe.set_user(self.mgr_user)
        after_other_stamp = get_pwa_sync_stamp()["stamp"]
        self.assertEqual(base_stamp, after_other_stamp)

        # Direct subordinate creates pending leave -> manager stamp and pending count MUST update
        frappe.set_user(self.lead_user)
        lead_la = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.lead_emp,
            "leave_type": TEST_LEAVE_TYPE,
            "from_date": "2026-12-23",
            "to_date": "2026-12-23",
            "leave_approver": self.mgr_user,
            "status": "Open",
            "description": "Direct leave",
        })
        lead_la.insert(ignore_permissions=True)

        frappe.set_user(self.mgr_user)
        updated = get_pwa_sync_stamp()
        self.assertNotEqual(base_stamp, updated["stamp"])
        self.assertGreaterEqual(updated["pending_team_count"], 1)
        self.assertIn("home_checkin_summary", updated)

    def test_team_requests_unified_filters_balances_and_actions(self):
        from hrms_custom.api.pwa_sync import action_team_request, get_team_requests_unified

        # Create Open Leave Application + Rejected Leave Application (docstatus=0) + Attendance Request
        frappe.set_user(self.lead_user)
        open_la = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.lead_emp,
            "leave_type": TEST_LEAVE_TYPE,
            "from_date": "2026-12-24",
            "to_date": "2026-12-24",
            "leave_approver": self.mgr_user,
            "status": "Open",
            "description": "Personal",
        })
        open_la.insert(ignore_permissions=True)

        frappe.set_user("Administrator")
        rej_la = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.lead_emp,
            "leave_type": TEST_LWP_TYPE,
            "from_date": "2026-12-28",
            "to_date": "2026-12-28",
            "leave_approver": self.mgr_user,
            "status": "Rejected",
            "description": "Already rejected",
        })
        rej_la.insert(ignore_permissions=True)
        # Force docstatus=0 rejected check
        frappe.db.set_value("Leave Application", rej_la.name, {"docstatus": 0, "status": "Rejected"})

        # Attendance Request from subordinate (Regularization with punches & custom time + WFH status-only)
        _ensure_attendance_reason("Regularization", "Missed Attendance")
        _ensure_attendance_reason("Work From Home", "Status Only")

        ck_in = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.lead_emp,
            "log_type": "IN",
            "time": "2026-12-09 09:45:00",
        })
        ck_in.flags.ignore_validate = True
        ck_in.insert(ignore_permissions=True)

        ck_out = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.lead_emp,
            "log_type": "OUT",
            "time": "2026-12-09 18:15:00",
        })
        ck_out.flags.ignore_validate = True
        ck_out.insert(ignore_permissions=True)

        arq = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.lead_emp,
            "from_date": "2026-12-09",
            "to_date": "2026-12-09",
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "13:00:00",
            "explanation": "Traffic",
        })
        arq.flags.ignore_validate = True
        arq.insert(ignore_permissions=True)
        frappe.db.set_value("Attendance Request", arq.name, "workflow_state", "Pending Approval")

        wfh_arq = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.lead_emp,
            "from_date": "2026-12-10",
            "to_date": "2026-12-10",
            "reason": "Work From Home",
            "explanation": "Remote work",
        })
        wfh_arq.flags.ignore_validate = True
        wfh_arq.insert(ignore_permissions=True)
        frappe.db.set_value("Attendance Request", wfh_arq.name, "workflow_state", "Pending Approval")

        frappe.set_user(self.mgr_user)
        res = get_team_requests_unified(status_filter="Pending", sort_order="newest")
        names = [it["name"] for it in res["items"]]
        self.assertIn(open_la.name, names)
        self.assertIn(arq.name, names)
        self.assertIn(wfh_arq.name, names)
        self.assertNotIn(rej_la.name, names)

        # Compensatory Leave Request must NOT throw AttributeError for missing posting_date
        frappe.set_user("Administrator")
        clr = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.lead_emp,
            "leave_type": TEST_COMPOFF_TYPE,
            "work_from_date": "2026-12-06",
            "work_end_date": "2026-12-06",
            "reason": "Sunday release",
        })
        clr.flags.ignore_validate = True
        clr.insert(ignore_permissions=True)
        frappe.set_user(self.mgr_user)
        res_with_clr = get_team_requests_unified(status_filter="Pending", sort_order="newest")
        clr_card = next((it for it in res_with_clr["items"] if it["name"] == clr.name), None)
        self.assertIsNotNone(clr_card)
        self.assertTrue(bool(clr_card.get("applied_on_label")))

        # Verify dynamic filter options come from Leave Type + Attendance Reason Link table
        self.assertIn(TEST_LEAVE_TYPE, res["filter_options"]["leave_types"])
        self.assertIn("Late In", res["filter_options"]["attendance_reasons"])
        self.assertIn("Comp-Off Credit", res["filter_options"]["comp_off_types"])

        # Verify applied_on_label, punches, and conditional applied_time_label
        la_card = next(it for it in res["items"] if it["name"] == open_la.name)
        self.assertIsNotNone(la_card["leave_balance"])
        self.assertFalse(la_card["insufficient_balance"])
        self.assertTrue(bool(la_card.get("applied_on_label")))

        reg_card = next(it for it in res["items"] if it["name"] == arq.name)
        self.assertTrue(reg_card["has_time_coverage"])
        self.assertEqual(reg_card["applied_time_label"], "09:00 AM – 01:00 PM")
        self.assertIn("09:45 AM", reg_card["punch_summary"])
        self.assertIn("06:15 PM", reg_card["punch_summary"])
        self.assertTrue(bool(reg_card.get("applied_on_label")))

        wfh_card = next(it for it in res["items"] if it["name"] == wfh_arq.name)
        self.assertFalse(wfh_card["has_time_coverage"])
        self.assertEqual(wfh_card["applied_time_label"], "")
        self.assertEqual(wfh_card["punch_summary"], "No check-ins")
        self.assertTrue(bool(wfh_card.get("applied_on_label")))

        # Filter by Leave Type specifically
        only_leave = get_team_requests_unified(request_type=TEST_LEAVE_TYPE, status_filter="Pending")
        self.assertEqual([it["name"] for it in only_leave["items"]], [open_la.name])

        # Approve Leave Application cleanly (must not raise DocstatusTransitionError with auto_submit)
        act_la = action_team_request("Leave Application", open_la.name, "Approve")
        self.assertEqual(act_la["status"], "Approved")
        self.assertEqual(frappe.db.get_value("Leave Application", open_la.name, "docstatus"), 1)

        # Reject Attendance Request with reason
        act_ar = action_team_request("Attendance Request", arq.name, "Reject", reason="Missing proof")
        self.assertEqual(act_ar["status"], "Rejected")
        self.assertEqual(frappe.db.get_value("Attendance Request", arq.name, "workflow_state"), "Rejected")

        # Self-approval / unauthorized caller blocked
        frappe.set_user(self.lead_user)
        self_la = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.lead_emp,
            "leave_type": TEST_LWP_TYPE,
            "from_date": "2026-12-29",
            "to_date": "2026-12-29",
            "leave_approver": self.mgr_user,
            "status": "Open",
        }).insert(ignore_permissions=True)
        with self.assertRaises(frappe.PermissionError):
            action_team_request("Leave Application", self_la.name, "Approve")

    def test_my_checkin_day_and_cycle_summary_without_shift_leaks(self):
        from hrms_custom.api.pwa_sync import get_my_attendance_cycle_summary, get_my_checkin_day

        frappe.set_user("Administrator")
        # Seed cycle attendance records in Dec 2026 cycle (26 Nov - 25 Dec)
        # 1) 2026-12-08: Grace Used (0 LOP)
        att_grace = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp_emp,
            "attendance_date": "2026-12-08",
            "status": "Present",
            "shift": TEST_SHIFT_GRACE,
            "in_time": "2026-12-08 09:20:00",
            "out_time": "2026-12-08 18:10:00",
            "working_hours": 8.83,
            "company": TEST_COMPANY,
            "custom_late_grace_used": 1,
        }).insert(ignore_permissions=True)
        att_grace.submit()

        # 2) 2026-12-09: Half-Day Late LOP ABOVE grace time limit (09:45 > 09:30 cutoff)
        att_limit = frappe.get_doc({
            "doctype": "Attendance",
            "employee": self.emp_emp,
            "attendance_date": "2026-12-09",
            "status": "Half Day",
            "half_day_status": "Present",
            "shift": TEST_SHIFT_GRACE,
            "in_time": "2026-12-09 09:45:00",
            "out_time": "2026-12-09 18:15:00",
            "working_hours": 8.5,
            "company": TEST_COMPANY,
            "custom_late_lop_applied": 1,
        }).insert(ignore_permissions=True)
        att_limit.submit()

        # 3) 2026-12-10: Paid Half-Day Leave (0 LOP) -> MUST classify as 'leave', NOT 'lop'
        half_la = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.emp_emp,
            "leave_type": TEST_LEAVE_TYPE,
            "from_date": "2026-12-10",
            "to_date": "2026-12-10",
            "half_day": 1,
            "half_day_date": "2026-12-10",
            "status": "Approved",
            "company": TEST_COMPANY,
        }).insert(ignore_permissions=True)
        half_la.submit()
        att_half_name = frappe.db.get_value(
            "Attendance",
            {"employee": self.emp_emp, "attendance_date": "2026-12-10", "docstatus": 1},
            "name",
        )
        self.assertTrue(att_half_name)
        frappe.db.set_value("Attendance", att_half_name, {"half_day_status": "Present", "working_hours": 4.5})

        # 4) 2026-12-09: Rejected Attendance Request should appear in day popup
        ar_rej = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp_emp,
            "reason": "Late In",
            "from_date": "2026-12-09",
            "to_date": "2026-12-09",
            "explanation": "Traffic delay",
            "company": TEST_COMPANY,
        })
        ar_rej.flags.ignore_validate = True
        ar_rej.insert(ignore_permissions=True)
        ar_rej.db_set("workflow_state", "Rejected")

        # Query as regular employee (must NOT throw 403 PermissionError)
        frappe.set_user(self.emp_user)
        day_grace = get_my_checkin_day("2026-12-08")
        self.assertEqual(day_grace["late_status"], "Grace Used")
        self.assertNotIn("shift_info", day_grace)

        day_info = get_my_checkin_day("2026-12-09")
        self.assertNotIn("shift_info", day_info)
        self.assertFalse(day_info["is_future"])
        self.assertEqual(day_info["late_status"], "Above Time Limit")
        self.assertTrue(any(r["name"] == ar_rej.name and r["status"] == "Rejected" for r in day_info["requests"]))

        day_leave = get_my_checkin_day("2026-12-10")
        self.assertTrue(any(l["name"] == half_la.name and l["status"] == "Approved" for l in day_leave["leaves"]))

        future_info = get_my_checkin_day(str(add_days(getdate(today()), 5)))
        self.assertTrue(future_info["is_future"])
        self.assertEqual(future_info["attendance_status"], "Upcoming")

        summary = get_my_attendance_cycle_summary("2026-12-12")
        self.assertEqual(summary["cycle_start"], "2026-11-26")
        self.assertEqual(summary["cycle_end"], "2026-12-25")
        self.assertTrue(summary["grace_enabled"])
        self.assertEqual(summary["grace_period_mins"], 15)
        self.assertEqual(summary["grace_time_limit_mins"], 30)
        self.assertEqual(summary["grace_used"], 1)
        self.assertEqual(summary["max_grace_days"], 2)
        self.assertEqual(summary["grace_remaining"], 1)
        self.assertEqual(summary["above_time_limit_count"], 1)
        self.assertEqual(summary["above_time_limit_lop_days"], 0.5)
        self.assertEqual(summary["exceeded_grace_count"], 0)
        self.assertEqual(summary["day_statuses"]["2026-12-08"]["kind"], "grace")
        self.assertEqual(summary["day_statuses"]["2026-12-09"]["kind"], "lop")
        self.assertEqual(summary["day_statuses"]["2026-12-10"]["kind"], "leave")
        self.assertEqual(summary["day_statuses"]["2026-12-06"]["kind"], "wo")
        next_day_str = str(add_days(getdate(today()), 1))
        if next_day_str in summary["day_statuses"]:
            self.assertEqual(summary["day_statuses"][next_day_str]["kind"], "future")
        self.assertNotIn("shift_name", summary)
        self.assertNotIn("start_time", summary)

        # Dec -> Jan cycle boundary
        dec_jan = get_my_attendance_cycle_summary("2026-12-28")
        self.assertEqual(dec_jan["cycle_start"], "2026-12-26")
        self.assertEqual(dec_jan["cycle_end"], "2027-01-25")

        # Shift with enable_late_entry_marking == 0 returns grace_enabled == False
        frappe.db.set_value("Employee", self.emp_emp, "default_shift", TEST_SHIFT_NO_LATE)
        no_late_summary = get_my_attendance_cycle_summary("2026-12-12")
        self.assertFalse(no_late_summary["grace_enabled"])

    def test_my_team_bfs_hierarchy_tree_no_late_fix_and_indirect_balances(self):
        from hrms_custom.api.team_attendance import (
            get_my_reporting_tree,
            get_team_attendance_status,
            get_team_member_checkin_day,
        )

        frappe.set_user("Administrator")
        # Create an Approved Leave for lead_emp on 2026-12-11 and Late checkin for emp_emp on shift WITHOUT late marking
        frappe.db.set_value("Employee", self.emp_emp, "default_shift", TEST_SHIFT_NO_LATE)
        _ensure_shift_assignment(self.emp_emp, TEST_SHIFT_NO_LATE, start_date="2026-01-01")
        ck = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp_emp,
            "log_type": "IN",
            "time": "2026-12-11 09:25:00",
            "shift": TEST_SHIFT_NO_LATE,
        })
        ck.flags.ignore_validate = True
        ck.insert(ignore_permissions=True)

        la_lead = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.lead_emp,
            "leave_type": TEST_LEAVE_TYPE,
            "from_date": "2026-12-11",
            "to_date": "2026-12-11",
            "leave_approver": self.mgr_user,
            "status": "Approved",
            "company": TEST_COMPANY,
        }).insert(ignore_permissions=True)
        la_lead.submit()

        frappe.set_user(self.mgr_user)
        team_status = get_team_attendance_status("2026-12-11")
        # direct_count=1 (lead_emp), indirect_count=1 (emp_emp) from full BFS
        self.assertEqual(team_status["direct_count"], 1)
        self.assertEqual(team_status["indirect_count"], 1)

        by_emp = {e["employee"]: e for e in team_status["employees"]}
        self.assertIn(self.lead_emp, by_emp)
        self.assertEqual(by_emp[self.lead_emp]["category"], "On Leave / WFH")
        self.assertEqual(by_emp[self.lead_emp]["reporting_level"], "direct")

        # enable_late_entry_marking == 0 -> On Time (never Late In!)
        self.assertEqual(by_emp[self.emp_emp]["category"], "On Time")
        self.assertEqual(by_emp[self.emp_emp]["reporting_level"], "indirect")

        tree = get_my_reporting_tree("2026-12-11")
        self.assertEqual(tree["direct_count"], 1)
        self.assertEqual(tree["indirect_count"], 1)
        lead_node = next(n for n in tree["nodes"] if n["employee"] == self.lead_emp)
        self.assertEqual(lead_node["direct_reports_count"], 1)
        self.assertEqual(lead_node["total_subordinates_count"], 1)

        # Manager fetches INDIRECT report's punches + non-LWP leave balances (no 403!)
        detail = get_team_member_checkin_day(self.emp_emp, "2026-12-11")
        self.assertEqual(detail["employee"], self.emp_emp)
        self.assertTrue(len(detail["logs"]) >= 1)
        bal_types = [b["leave_type"] for b in detail["leave_balances"]]
        self.assertIn(TEST_LEAVE_TYPE, bal_types)
        self.assertNotIn(TEST_LWP_TYPE, bal_types)

        # Unrelated employee MUST be blocked with PermissionError
        with self.assertRaises(frappe.PermissionError):
            get_team_member_checkin_day(self.other_emp, "2026-12-11")

    def test_hrms_page_context_renders_without_illegal_template(self):
        from hrms_custom.www.hrms import get_context

        frappe.set_user("Guest")
        ctx = get_context(frappe._dict())
        html = ctx.stock_html or ""
        self.assertIn("<title>Aionion HR</title>", html)
        self.assertIn("hrms_custom.api.pwa_sync.get_webmanifest", html)
        self.assertIn("aionionOpenMyTeam", html)

    def test_team_requests_search_and_like_escaping(self):
        from hrms_custom.api.pwa_sync import get_team_requests_unified

        frappe.set_user("Administrator")
        la_lead = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.lead_emp,
            "leave_type": TEST_LEAVE_TYPE,
            "from_date": "2026-12-18",
            "to_date": "2026-12-18",
            "leave_approver": self.mgr_user,
            "status": "Open",
            "description": "Lead planned leave",
            "company": TEST_COMPANY,
        }).insert(ignore_permissions=True)

        la_emp = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.lead_emp,
            "reason": "Work From Home",
            "from_date": "2026-12-19",
            "to_date": "2026-12-19",
            "explanation": "WFH test",
            "company": TEST_COMPANY,
        }).insert(ignore_permissions=True)

        frappe.set_user(self.mgr_user)
        by_code = get_team_requests_unified(status_filter="Pending", search=self.lead_emp)
        names_by_code = [it["name"] for it in by_code["items"]]
        self.assertIn(la_lead.name, names_by_code)
        self.assertIn(la_emp.name, names_by_code)
        self.assertGreaterEqual(by_code["pending_count"], 2)

        lead_full_name = frappe.db.get_value("Employee", self.lead_emp, "employee_name") or ""
        partial = lead_full_name[:4]
        by_name = get_team_requests_unified(status_filter="Pending", search=partial)
        self.assertIn(la_lead.name, [it["name"] for it in by_name["items"]])

        # SQL LIKE wildcards must be escaped and NOT match all employees
        wildcard_res = get_team_requests_unified(status_filter="Pending", search="%")
        self.assertEqual(wildcard_res["items"], [])

        none_res = get_team_requests_unified(status_filter="Pending", search="ZZZ_NONEXISTENT_EMP_999")
        self.assertEqual(none_res["items"], [])

    def test_grouped_checkin_history_multiple_punches_and_pagination(self):
        from hrms_custom.api.pwa_sync import get_my_checkin_history_grouped

        frappe.set_user("Administrator")
        # Day 1 (2026-12-10): 2 INs and 2 OUTs (one auto-closed) -> 4 punches in 1 day card
        for log_type, ts, auto_closed in [
            ("IN", "2026-12-10 09:00:00", 0),
            ("OUT", "2026-12-10 13:00:00", 0),
            ("IN", "2026-12-10 14:00:00", 0),
            ("OUT", "2026-12-10 18:30:00", 1),
        ]:
            ck = frappe.get_doc({
                "doctype": "Employee Checkin",
                "employee": self.emp_emp,
                "log_type": log_type,
                "time": ts,
                "custom_auto_closed": auto_closed,
                "device_id": "HQ Gate",
            })
            ck.flags.ignore_validate = True
            ck.insert(ignore_permissions=True)

        # Day 2 (2026-12-09): 1 IN and 1 OUT
        for log_type, ts in [
            ("IN", "2026-12-09 09:15:00"),
            ("OUT", "2026-12-09 17:15:00"),
        ]:
            ck = frappe.get_doc({
                "doctype": "Employee Checkin",
                "employee": self.emp_emp,
                "log_type": log_type,
                "time": ts,
                "device_id": "Branch A",
            })
            ck.flags.ignore_validate = True
            ck.insert(ignore_permissions=True)

        frappe.set_user(self.emp_user)
        page1 = get_my_checkin_history_grouped(limit_days=1, offset_days=0)
        self.assertTrue(page1["has_more"])
        self.assertEqual(len(page1["days"]), 1)
        d1 = page1["days"][0]
        self.assertEqual(d1["date"], "2026-12-10")
        self.assertEqual(d1["punch_count"], 4)
        self.assertEqual(d1["span_label"], "8h 30m")
        self.assertEqual([p["log_type"] for p in d1["punches"]], ["IN", "OUT", "IN", "OUT"])
        self.assertEqual(d1["punches"][3]["custom_auto_closed"], 1)
        self.assertEqual(d1["punches"][0]["location"], "HQ Gate")

        page2 = get_my_checkin_history_grouped(limit_days=1, offset_days=1)
        self.assertEqual(len(page2["days"]), 1)
        self.assertEqual(page2["days"][0]["date"], "2026-12-09")
        self.assertEqual(page2["days"][0]["punch_count"], 2)
        self.assertEqual(page2["days"][0]["span_label"], "8h 00m")

    def test_home_checkin_summary_auto_closes_past_cutoff_in(self):
        from frappe.utils import add_days, today
        from hrms_custom.api.pwa_sync import get_pwa_sync_stamp

        frappe.set_user("Administrator")
        past_day = str(add_days(today(), -2))
        ck = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp_emp,
            "log_type": "IN",
            "time": f"{past_day} 09:00:00",
            "shift": TEST_SHIFT_GRACE,
        })
        ck.flags.ignore_validate = True
        ck.insert(ignore_permissions=True)

        frappe.set_user(self.emp_user)
        res = get_pwa_sync_stamp()
        summary = res["home_checkin_summary"]
        self.assertEqual(summary["last_log_type"], "OUT")

        auto_out = frappe.db.get_value(
            "Employee Checkin",
            {"employee": self.emp_emp, "log_type": "OUT", "custom_auto_closed": 1},
            ["name", "time", "custom_auto_closed"],
            as_dict=True,
        )
        self.assertIsNotNone(auto_out)
        self.assertEqual(auto_out.custom_auto_closed, 1)

    def test_my_rejection_reasons_returns_only_own_reasons(self):
        from hrms_custom.api.pwa_sync import action_team_request, get_my_rejection_reasons

        frappe.set_user("Administrator")
        la = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.emp_emp,
            "leave_type": TEST_LEAVE_TYPE,
            "from_date": "2026-12-21",
            "to_date": "2026-12-21",
            "leave_approver": self.lead_user,
            "status": "Open",
            "company": TEST_COMPANY,
        }).insert(ignore_permissions=True)

        frappe.set_user(self.lead_user)
        action_team_request(
            doctype="Leave Application",
            docname=la.name,
            action="Reject",
            reason="Please reschedule to next week",
            expected_modified=str(la.modified),
        )

        frappe.set_user(self.emp_user)
        own_res = get_my_rejection_reasons()
        self.assertEqual(own_res["by_docname"].get(la.name), "Please reschedule to next week")

        frappe.set_user(self.other_user)
        other_res = get_my_rejection_reasons()
        self.assertNotIn(la.name, other_res["by_docname"])

    def test_future_approved_leave_and_holiday_visible_in_pwa_calendar(self):
        from hrms_custom.api.pwa_sync import get_my_attendance_cycle_summary, get_my_checkin_day

        frappe.set_user("Administrator")
        fut_leave_day = add_days(getdate(today()), 2)
        fut_hol_day = add_days(getdate(today()), 3)
        fut_plain_day = add_days(getdate(today()), 4)

        hl = frappe.get_doc("Holiday List", TEST_HL)
        if str(fut_hol_day) not in {str(h.holiday_date) for h in hl.holidays}:
            hl.append("holidays", {"holiday_date": str(fut_hol_day), "description": "Future Test Holiday", "weekly_off": 0})
            hl.save(ignore_permissions=True)

        la = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.emp_emp,
            "leave_type": TEST_LEAVE_TYPE,
            "from_date": str(fut_leave_day),
            "to_date": str(fut_leave_day),
            "total_leave_days": 1.0,
            "leave_approver": self.lead_user,
            "status": "Approved",
            "company": TEST_COMPANY,
        })
        la.flags.ignore_validate = True
        la.insert(ignore_permissions=True)
        if la.docstatus == 0:
            la.submit()

        frappe.set_user(self.emp_user)
        summary = get_my_attendance_cycle_summary(str(fut_leave_day))
        self.assertEqual(summary["day_statuses"][str(fut_leave_day)]["kind"], "leave")
        if str(fut_hol_day) in summary["day_statuses"]:
            self.assertEqual(summary["day_statuses"][str(fut_hol_day)]["kind"], "wo")
        if str(fut_plain_day) in summary["day_statuses"]:
            self.assertEqual(summary["day_statuses"][str(fut_plain_day)]["kind"], "future")

        day_leave = get_my_checkin_day(str(fut_leave_day))
        self.assertTrue(day_leave["is_future"])
        self.assertEqual(day_leave["attendance_status"], "On Leave")
        self.assertTrue(any(l["name"] == la.name and l["status"] == "Approved" for l in day_leave["leaves"]))

        day_hol = get_my_checkin_day(str(fut_hol_day))
        self.assertTrue(day_hol["is_future"])
        self.assertEqual(day_hol["attendance_status"], "WO / Holiday")
