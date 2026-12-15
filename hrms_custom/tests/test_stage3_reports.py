from datetime import date, datetime, timedelta
import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import get_datetime, getdate

from hrms_custom.api.attendance_report import get_checkin_log
from hrms_custom.hrms_custom.report.consolidated_attendance_sheet.consolidated_attendance_sheet import (
    execute as consolidated_execute,
)
from hrms_custom.hrms_custom.report.employee_checkin_summary.employee_checkin_summary import (
    execute as checkin_summary_execute,
)

TEST_COMPANY = "_Test S3R Company"
TEST_ABBR = "_TS3R"
TEST_HL = "_Test S3R Holiday List"
SHIFT_DAY = "_Test S3R Day Shift"
SHIFT_NIGHT = "_Test S3R Night Shift"
LOC_1 = "_Test S3R Loc 1"
LOC_2 = "_Test S3R Loc 2"
USER_1 = "test_s3r_emp1@example.com"
USER_2 = "test_s3r_emp2@example.com"
USER_LEAVER = "test_s3r_leaver@example.com"

CYCLE_START = "2026-11-26"
CYCLE_END = "2026-12-25"


def _ensure_leave_type(name, is_lwp=0, is_compensatory=0):
    if not frappe.db.exists("Leave Type", name):
        frappe.get_doc({
            "doctype": "Leave Type",
            "leave_type_name": name,
            "is_lwp": is_lwp,
            "is_compensatory": is_compensatory,
            "allow_negative": 0,
        }).insert(ignore_permissions=True)


def _ensure_attendance_reason(name):
    if not frappe.db.exists("Attendance Reason", name):
        frappe.get_doc({
            "doctype": "Attendance Reason",
            "reason_name": name,
        }).insert(ignore_permissions=True)


class TestStage3Reports(IntegrationTestCase):
    """Tests for Phase A: Consolidated Attendance Sheet, Day-Click Popup, and Employee Checkin Summary."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")

        _ensure_leave_type("Loss of Pay", is_lwp=1)
        _ensure_leave_type("Leave Without Pay", is_lwp=1)
        _ensure_leave_type("Casual Leave", is_lwp=0)
        _ensure_leave_type("Compensatory Off", is_lwp=0, is_compensatory=1)
        for reason in ("Regularization", "On Duty", "Work From Home", "Late In", "Early Out", "Week Off Credit"):
            _ensure_attendance_reason(reason)

        if not frappe.db.exists("Company", TEST_COMPANY):
            frappe.get_doc({
                "doctype": "Company",
                "company_name": TEST_COMPANY,
                "abbr": TEST_ABBR,
                "default_currency": "INR",
                "country": "India",
            }).insert(ignore_permissions=True)

        if not frappe.db.exists("Holiday List", TEST_HL):
            holidays = []
            d = getdate("2026-11-01")
            end = getdate("2026-12-31")
            while d <= end:
                if d.weekday() == 6:  # Sunday
                    holidays.append({
                        "holiday_date": str(d),
                        "description": "Sunday",
                        "weekly_off": 1,
                    })
                d += timedelta(days=1)
            frappe.get_doc({
                "doctype": "Holiday List",
                "holiday_list_name": TEST_HL,
                "from_date": "2026-11-01",
                "to_date": "2026-12-31",
                "country": "India",
                "holidays": holidays,
            }).insert(ignore_permissions=True)

        frappe.db.set_value("Company", TEST_COMPANY, "default_holiday_list", TEST_HL)

        if not frappe.db.exists(
            "Holiday List Assignment",
            {"applicable_for": "Company", "assigned_to": TEST_COMPANY, "docstatus": 1},
        ):
            hla = frappe.get_doc({
                "doctype": "Holiday List Assignment",
                "applicable_for": "Company",
                "assigned_to": TEST_COMPANY,
                "holiday_list": TEST_HL,
                "from_date": "2026-11-01",
            })
            hla.insert(ignore_permissions=True)
            hla.submit()

        for sname, start_t, end_t in [
            (SHIFT_DAY, "09:00:00", "18:00:00"),
            (SHIFT_NIGHT, "22:00:00", "06:00:00"),
        ]:
            if not frappe.db.exists("Shift Type", sname):
                frappe.get_doc({
                    "doctype": "Shift Type",
                    "name": sname,
                    "shift_type_name": sname,
                    "start_time": start_t,
                    "end_time": end_t,
                    "enable_late_entry_marking": 1,
                    "late_entry_grace_period": 16,
                    "custom_late_entry_grace_days": 5,
                    "custom_late_entry_grace_day_time_limit": 31,
                    "working_hours_threshold_for_half_day": 8,
                    "working_hours_threshold_for_absent": 4,
                    "holiday_list": TEST_HL,
                    "enable_auto_attendance": 0,
                }).insert(ignore_permissions=True)

        for lname, lat, lng in [(LOC_1, 13.0827, 80.2707), (LOC_2, 13.0500, 80.2500)]:
            if not frappe.db.exists("Shift Location", lname):
                frappe.get_doc({
                    "doctype": "Shift Location",
                    "location_name": lname,
                    "latitude": lat,
                    "longitude": lng,
                    "checkin_radius": 200,
                }).insert(ignore_permissions=True)

        cls.emp1 = cls._ensure_employee(USER_1, "S3R Emp One", "2026-10-01", status="Active")
        cls.emp2 = cls._ensure_employee(USER_2, "S3R Emp Two", "2026-12-02", status="Active")
        cls.emp_leaver = cls._ensure_employee(
            USER_LEAVER, "S3R Leaver", "2026-10-01", status="Left", relieving_date="2026-12-03"
        )
        cls._ensure_leave_allocation(cls.emp1, "Casual Leave", 10.0)
        frappe.db.commit()

    @classmethod
    def _ensure_employee(cls, email, full_name, doj, status="Active", relieving_date=None):
        if not frappe.db.exists("User", email):
            u = frappe.get_doc({
                "doctype": "User",
                "email": email,
                "first_name": full_name.split()[0],
                "last_name": full_name.split()[-1],
                "enabled": 1,
                "send_welcome_email": 0,
            })
            u.insert(ignore_permissions=True)
            u.add_roles("Employee", "HR Manager")
        emp = frappe.db.get_value("Employee", {"user_id": email}, "name")
        if not emp:
            doc = frappe.get_doc({
                "doctype": "Employee",
                "first_name": full_name,
                "gender": "Male",
                "date_of_birth": "1995-01-01",
                "date_of_joining": doj,
                "relieving_date": relieving_date,
                "company": TEST_COMPANY,
                "user_id": email,
                "status": status,
                "employee_number": email.split("@")[0].upper(),
                "custom_roles_responsibilities": "Test",
                "ctc": 100000,
            })
            doc.insert(ignore_permissions=True)
            emp = doc.name
        return emp

    @classmethod
    def _ensure_leave_allocation(cls, emp, leave_type, total):
        if not frappe.db.exists(
            "Leave Allocation",
            {"employee": emp, "leave_type": leave_type, "docstatus": 1},
        ):
            la = frappe.get_doc({
                "doctype": "Leave Allocation",
                "employee": emp,
                "leave_type": leave_type,
                "from_date": "2026-04-01",
                "to_date": "2027-03-31",
                "new_leaves_allocated": total,
            })
            la.insert(ignore_permissions=True)
            la.submit()

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        emps = [e for e in (getattr(cls, "emp1", None), getattr(cls, "emp2", None), getattr(cls, "emp_leaver", None)) if e]
        for dt in ("Employee Checkin", "Attendance", "Attendance Request", "Leave Application", "Compensatory Leave Request", "Shift Assignment", "Leave Allocation"):
            for name in frappe.get_all(dt, filters={"employee": ["in", emps]}, pluck="name"):
                doc = frappe.get_doc(dt, name)
                if doc.docstatus == 1:
                    doc.cancel()
                frappe.delete_doc(dt, name, force=1)
        for emp in emps:
            if frappe.db.exists("Employee", emp):
                frappe.delete_doc("Employee", emp, force=1)
        for u in (USER_1, USER_2, USER_LEAVER):
            if frappe.db.exists("User", u):
                frappe.delete_doc("User", u, force=1)
        for sname in (SHIFT_DAY, SHIFT_NIGHT):
            if frappe.db.exists("Shift Type", sname):
                frappe.delete_doc("Shift Type", sname, force=1)
        for lname in (LOC_1, LOC_2):
            if frappe.db.exists("Shift Location", lname):
                frappe.delete_doc("Shift Location", lname, force=1)
        for hla in frappe.get_all(
            "Holiday List Assignment",
            filters={"applicable_for": "Company", "assigned_to": TEST_COMPANY},
            pluck="name",
        ):
            doc = frappe.get_doc("Holiday List Assignment", hla)
            if doc.docstatus == 1:
                doc.cancel()
            frappe.delete_doc("Holiday List Assignment", hla, force=1)
        if frappe.db.exists("Holiday List", TEST_HL):
            frappe.delete_doc("Holiday List", TEST_HL, force=1)
        if frappe.db.exists("Company", TEST_COMPANY):
            frappe.delete_doc("Company", TEST_COMPANY, force=1)
        frappe.db.commit()
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        emps = [self.emp1, self.emp2, self.emp_leaver]
        for dt in ("Employee Checkin", "Attendance", "Attendance Request", "Leave Application", "Compensatory Leave Request", "Shift Assignment"):
            for name in frappe.get_all(dt, filters={"employee": ["in", emps]}, pluck="name"):
                doc = frappe.get_doc(dt, name)
                if doc.docstatus == 1:
                    doc.cancel()
                frappe.delete_doc(dt, name, force=1)
        frappe.db.commit()

    def _make_att(self, emp, att_date, status="Present", shift=SHIFT_DAY, **kwargs):
        doc = frappe.get_doc({
            "doctype": "Attendance",
            "employee": emp,
            "company": TEST_COMPANY,
            "attendance_date": att_date,
            "status": status,
            "shift": shift,
            **kwargs,
        })
        doc.insert(ignore_permissions=True)
        doc.submit()
        return doc

    def _make_checkin(self, emp, log_type, dt_str, shift=SHIFT_DAY, shift_start=None, location=None, auto_closed=0):
        doc = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": emp,
            "log_type": log_type,
            "time": get_datetime(dt_str),
            "shift": shift,
            "shift_start": get_datetime(shift_start) if shift_start else None,
            "custom_validated_shift_location": location,
            "custom_auto_closed": auto_closed,
        })
        doc.flags.ignore_validate = True
        doc.insert(ignore_permissions=True)
        return doc

    def _run_consolidated(self, **extra):
        f = frappe._dict({
            "filter_based_on": "Date Range",
            "start_date": CYCLE_START,
            "end_date": "2026-12-05",
            "company": TEST_COMPANY,
            "include_company_descendants": 1,
            "summarized_view": 0,
            **extra,
        })
        return consolidated_execute(f)

    def test_01_half_day_late_lop_and_missing_checkout_render_0_5_not_full_lop(self):
        # 26 Nov: Late LOP (Half Day + Loss of Pay)
        self._make_att(
            self.emp1, "2026-11-26", status="Half Day", half_day_status="Absent",
            leave_type="Loss of Pay", working_hours=8.0, custom_late_lop_applied=1,
            in_time=get_datetime("2026-11-26 09:35:00"), out_time=get_datetime("2026-11-26 18:00:00"),
        )
        # 27 Nov: Stage 2/3 Missing Checkout (Half Day + Loss of Pay + custom_absent_due_to_missing_checkout=1)
        self._make_att(
            self.emp1, "2026-11-27", status="Half Day", half_day_status="Absent",
            leave_type="Loss of Pay", custom_absent_due_to_missing_checkout=1,
            custom_absent_reason="Missing final checkout (auto-closed by scheduler)",
            in_time=get_datetime("2026-11-27 09:05:00"),
        )
        # 28 Nov: Full-Day LOP Leave
        self._make_att(self.emp1, "2026-11-28", status="On Leave", leave_type="Loss of Pay")

        cols, data, msg, _ = self._run_consolidated(employee=self.emp1)
        row = next(r for r in data if r.get("employee") == self.emp1)

        self.assertEqual(row["26-11-2026"], "HD/LOP")
        self.assertEqual(row["27-11-2026"], "M(CO)")
        self.assertEqual(row["28-11-2026"], "LOP")
        # 0.5 + 0.5 + 1.0 = 2.0 LOP days (NOT 3.0)
        self.assertEqual(row["total_lop_absent"], 2.0)

    def test_02_rejected_and_cancelled_attendance_requests_excluded_from_pending(self):
        self._make_att(self.emp1, "2026-11-26", status="Present")
        self._make_att(self.emp1, "2026-11-27", status="Present")

        ar_rej = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp1,
            "company": TEST_COMPANY,
            "from_date": "2026-11-26",
            "to_date": "2026-11-26",
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "Rejected test",
        })
        ar_rej.flags.ignore_validate = True
        ar_rej.insert(ignore_permissions=True)
        frappe.db.set_value("Attendance Request", ar_rej.name, "workflow_state", "Rejected")

        ar_pnd = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp1,
            "company": TEST_COMPANY,
            "from_date": "2026-11-27",
            "to_date": "2026-11-27",
            "reason": "On Duty",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "Pending test",
        })
        ar_pnd.flags.ignore_validate = True
        ar_pnd.insert(ignore_permissions=True)
        frappe.db.set_value("Attendance Request", ar_pnd.name, "workflow_state", "Pending Approval")

        cols, data, msg, _ = self._run_consolidated(employee=self.emp1)
        row = next(r for r in data if r.get("employee") == self.emp1)
        self.assertEqual(row["26-11-2026"], "P")
        self.assertEqual(row["27-11-2026"], "OD-PND")
        self.assertIn("Requests (1 Days)", msg)
        self.assertIn(">1 <span", msg)

    def test_03_duplicate_blank_shift_and_shift_change_consolidated_to_single_employee_row(self):
        self._make_att(self.emp1, "2026-11-26", status="Present", shift=SHIFT_DAY)
        self._make_att(self.emp1, "2026-11-27", status="On Leave", leave_type="Casual Leave", shift=None)
        self._make_att(self.emp1, "2026-11-28", status="Present", shift=SHIFT_NIGHT)

        cols, data, msg, _ = self._run_consolidated(employee=self.emp1)
        emp_rows = [r for r in data if r.get("employee") == self.emp1]
        self.assertEqual(len(emp_rows), 1)
        self.assertEqual(emp_rows[0]["26-11-2026"], "P")
        self.assertEqual(emp_rows[0]["27-11-2026"], "CL")
        self.assertEqual(emp_rows[0]["28-11-2026"], "P")

    def test_04_doj_and_relieving_date_suppress_pre_join_and_post_exit_wo_holidays(self):
        # emp2 joined 2026-12-02: Sunday 2026-11-29 must be blank, not WO
        # emp_leaver relieved 2026-12-03: 2026-12-04 & 2026-12-05 must be blank
        self._make_att(self.emp2, "2026-12-02", status="Present")
        self._make_att(self.emp_leaver, "2026-12-01", status="Present")

        cols, data, msg, _ = self._run_consolidated()
        row2 = next(r for r in data if r.get("employee") == self.emp2)
        row_leaver = next(r for r in data if r.get("employee") == self.emp_leaver)

        self.assertEqual(row2["29-11-2026"], "")
        self.assertEqual(row2["02-12-2026"], "P")
        self.assertEqual(row_leaver["01-12-2026"], "P")
        self.assertEqual(row_leaver["04-12-2026"], "")
        self.assertEqual(row_leaver["05-12-2026"], "")

    def test_05_multiday_leave_and_request_do_not_overwrite_weekly_off_or_holiday(self):
        # Approved Casual Leave 28 Nov (Sat) to 30 Nov (Mon); 29 Nov is Sunday (WO) -> no Attendance on 29 Nov
        self._make_att(self.emp1, "2026-11-28", status="On Leave", leave_type="Casual Leave", shift=None)
        self._make_att(self.emp1, "2026-11-30", status="On Leave", leave_type="Casual Leave", shift=None)
        la = frappe.get_doc({
            "doctype": "Leave Application",
            "employee": self.emp1,
            "company": TEST_COMPANY,
            "leave_type": "Casual Leave",
            "from_date": "2026-11-28",
            "to_date": "2026-11-30",
        })
        la.flags.ignore_validate = True
        la.insert(ignore_permissions=True)
        la.db_set("status", "Approved")
        la.db_set("docstatus", 1)

        cols, data, msg, _ = self._run_consolidated(employee=self.emp1)
        row = next(r for r in data if r.get("employee") == self.emp1)
        self.assertEqual(row["28-11-2026"], "CL")
        self.assertEqual(row["29-11-2026"], "WO")
        self.assertEqual(row["30-11-2026"], "CL")
        self.assertEqual(row["total_paid_leave"], 2.0)

    def test_06_half_day_paid_leave_with_work_vs_absent_and_half_day_reg_od(self):
        # 26 Nov: Half Day Casual Leave + worked other half -> HD/CL (0.5 Present + 0.5 Paid Leave = 0 LOP)
        att26 = self._make_att(
            self.emp1, "2026-11-26", status="Half Day", half_day_status="Present", leave_type="Casual Leave", working_hours=4.5,
        )
        att26.db_set("half_day_status", "Present")
        # 27 Nov: Half Day Casual Leave + skipped other half -> HD/CL+A (0.5 Paid Leave + 0.5 Absent)
        self._make_att(
            self.emp1, "2026-11-27", status="Half Day", half_day_status="Absent", leave_type="Casual Leave",
        )
        # 28 Nov: Stage 3 Half-Day Regularization
        ar_hd = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp1,
            "company": TEST_COMPANY,
            "from_date": "2026-11-28",
            "to_date": "2026-11-28",
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "13:30:00",
            "half_day": 1,
            "half_day_date": "2026-11-28",
            "explanation": "Half day reg",
        })
        ar_hd.flags.ignore_validate = True
        ar_hd.insert(ignore_permissions=True)
        ar_hd.db_set("workflow_state", "Approved")
        ar_hd.db_set("docstatus", 1)
        self._make_att(
            self.emp1, "2026-11-28", status="Half Day", half_day_status="Absent",
            working_hours=4.5, custom_attendance_request=ar_hd.name,
        )

        cols, data, msg, _ = self._run_consolidated(employee=self.emp1)
        row = next(r for r in data if r.get("employee") == self.emp1)
        self.assertEqual(row["26-11-2026"], "HD/CL")
        self.assertEqual(row["27-11-2026"], "HD/CL+A")
        self.assertEqual(row["28-11-2026"], "HD/REG")

    def test_07_disjoint_on_duty_with_late_lop_and_regularized_missing_checkout(self):
        # 26 Nov: Approved On Duty, but Attendance marked Half Day LOP due to late arrival
        ar_od = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp1,
            "company": TEST_COMPANY,
            "from_date": "2026-11-26",
            "to_date": "2026-11-26",
            "reason": "On Duty",
            "custom_from_time": "14:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "Afternoon OD",
        })
        ar_od.flags.ignore_validate = True
        ar_od.insert(ignore_permissions=True)
        ar_od.db_set("workflow_state", "Approved")
        ar_od.db_set("docstatus", 1)
        self._make_att(
            self.emp1, "2026-11-26", status="Half Day", half_day_status="Absent",
            leave_type="Loss of Pay", custom_late_lop_applied=1, custom_attendance_request=ar_od.name,
        )

        # 27 Nov: Missing Checkout regularized to Present (custom_absent_due_to_missing_checkout preserved as 1)
        ar_reg = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp1,
            "company": TEST_COMPANY,
            "from_date": "2026-11-27",
            "to_date": "2026-11-27",
            "reason": "Regularization",
            "custom_from_time": "09:00:00",
            "custom_to_time": "18:00:00",
            "explanation": "Forgot punch out",
        })
        ar_reg.flags.ignore_validate = True
        ar_reg.insert(ignore_permissions=True)
        ar_reg.db_set("workflow_state", "Approved")
        ar_reg.db_set("docstatus", 1)
        self._make_att(
            self.emp1, "2026-11-27", status="Present", working_hours=9.0,
            custom_absent_due_to_missing_checkout=1, custom_attendance_request=ar_reg.name,
        )

        cols, data, msg, _ = self._run_consolidated(employee=self.emp1)
        row = next(r for r in data if r.get("employee") == self.emp1)
        self.assertEqual(row["26-11-2026"], "HD/LOP")
        self.assertEqual(row["27-11-2026"], "REG")

    def test_08_grace_days_p_g_and_compensatory_leave_request_woc_and_payable_days_cap(self):
        # 26 Nov: Grace consumed
        self._make_att(
            self.emp1, "2026-11-26", status="Present", custom_late_grace_used=1,
            in_time=get_datetime("2026-11-26 09:20:00"), out_time=get_datetime("2026-11-26 18:10:00"),
        )
        # 29 Nov (Sunday): Worked on Weekly Off -> Present + Pending Comp-Off Request
        self._make_att(self.emp1, "2026-11-29", status="Present")
        clr = frappe.get_doc({
            "doctype": "Compensatory Leave Request",
            "employee": self.emp1,
            "leave_type": "Compensatory Off",
            "work_from_date": "2026-11-29",
            "work_end_date": "2026-11-29",
            "reason": "Sunday deployment",
        })
        clr.flags.ignore_validate = True
        clr.insert(ignore_permissions=True)

        cols, data, msg, _ = self._run_consolidated(employee=self.emp1)
        row = next(r for r in data if r.get("employee") == self.emp1)
        self.assertEqual(row["26-11-2026"], "P(G)")
        self.assertEqual(row["29-11-2026"], "WOC-PND")
        self.assertEqual(row["total_grace_used"], 1)
        # 10 calendar days max in 26 Nov - 05 Dec
        self.assertLessEqual(row["payable_days"], 10.0)

    def test_09_summarized_view_matches_detailed_view_totals(self):
        self._make_att(self.emp1, "2026-11-26", status="Present", custom_late_grace_used=1)
        self._make_att(
            self.emp1, "2026-11-27", status="Half Day", half_day_status="Absent",
            leave_type="Loss of Pay", custom_late_lop_applied=1,
        )
        self._make_att(self.emp1, "2026-11-28", status="On Leave", leave_type="Casual Leave", shift=None)

        _, d_data, _, _ = self._run_consolidated(employee=self.emp1, summarized_view=0)
        _, s_data, _, _ = self._run_consolidated(employee=self.emp1, summarized_view=1)

        d_row = next(r for r in d_data if r.get("employee") == self.emp1)
        s_row = next(r for r in s_data if r.get("employee") == self.emp1)

        self.assertEqual(s_row["total_present"], d_row["total_present"])
        self.assertEqual(s_row["total_paid_leave"], d_row["total_paid_leave"])
        self.assertEqual(s_row["total_lop_absent"], d_row["total_lop_absent"])
        self.assertEqual(s_row["payable_days"], d_row["payable_days"])

    def test_10_get_checkin_log_returns_stage3_from_to_time_and_isolates_night_shift(self):
        ar = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp1,
            "company": TEST_COMPANY,
            "from_date": "2026-11-26",
            "to_date": "2026-11-26",
            "reason": "On Duty",
            "custom_from_time": "09:00:00",
            "custom_to_time": "13:30:00",
            "explanation": "Client meeting",
        })
        ar.flags.ignore_validate = True
        ar.insert(ignore_permissions=True)
        ar.db_set("workflow_state", "Approved")
        ar.db_set("docstatus", 1)

        att = self._make_att(
            self.emp1, "2026-11-26", status="Present", shift=SHIFT_NIGHT, working_hours=9.0,
            in_time=get_datetime("2026-11-26 22:00:00"), out_time=get_datetime("2026-11-27 06:00:00"),
            custom_attendance_request=ar.name,
        )
        # Previous shift OUT at 06:00 on 26 Nov (belongs to 25 Nov shift_start) must NOT leak into 26 Nov popup
        prev_out = self._make_checkin(
            self.emp1, "OUT", "2026-11-26 06:00:00", shift=SHIFT_NIGHT, shift_start="2026-11-25 22:00:00"
        )
        in_log = self._make_checkin(
            self.emp1, "IN", "2026-11-26 22:00:00", shift=SHIFT_NIGHT, shift_start="2026-11-26 22:00:00", location=LOC_1
        )
        next_out = self._make_checkin(
            self.emp1, "OUT", "2026-11-27 06:00:00", shift=SHIFT_NIGHT, shift_start="2026-11-26 22:00:00", location=LOC_1
        )
        frappe.db.set_value("Employee Checkin", in_log.name, "attendance", att.name)

        res = get_checkin_log(self.emp1, "2026-11-26")
        log_names = [l["name"] for l in res["logs"]]
        self.assertIn(in_log.name, log_names)
        self.assertIn(next_out.name, log_names)
        self.assertNotIn(prev_out.name, log_names)
        self.assertTrue(res.get("explanation_summary"))
        self.assertTrue(len(res.get("requests", [])) >= 1)
        self.assertEqual(res["requests"][0]["from_time"], "09:00")
        self.assertEqual(res["requests"][0]["to_time"], "13:30")

        # Also verify overnight OUT without Attendance or shift_start is picked up when employee is assigned Night Shift
        sa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": self.emp1,
            "shift_type": SHIFT_NIGHT,
            "start_date": "2026-11-28",
            "end_date": "2026-11-29",
            "status": "Active",
        })
        sa.flags.ignore_validate = True
        sa.insert(ignore_permissions=True)
        sa.submit()
        unlinked_in = self._make_checkin(self.emp1, "IN", "2026-11-28 22:00:00", shift=SHIFT_NIGHT, location=LOC_1)
        unlinked_out = self._make_checkin(self.emp1, "OUT", "2026-11-29 06:00:00", shift=SHIFT_NIGHT, location=LOC_1)
        res_unlinked = get_checkin_log(self.emp1, "2026-11-28")
        unlinked_names = [l["name"] for l in res_unlinked["logs"]]
        self.assertIn(unlinked_in.name, unlinked_names)
        self.assertIn(unlinked_out.name, unlinked_names)

    def test_11_checkin_summary_real_out_beats_auto_closed_and_subminute_0m_is_missing_out(self):
        # 26 Nov: Same-minute 15s accidental OUT -> Missing Check-out, NOT Completed
        self._make_checkin(self.emp1, "IN", "2026-11-26 19:55:10", location=LOC_1)
        self._make_checkin(self.emp1, "OUT", "2026-11-26 19:55:25", location=LOC_1)

        # 27 Nov: Real 18:10 OUT + later 23:00 auto-closed OUT -> Real OUT wins
        self._make_checkin(self.emp1, "IN", "2026-11-27 09:05:00", location=LOC_1)
        self._make_checkin(self.emp1, "OUT", "2026-11-27 18:10:00", location=LOC_2, auto_closed=0)
        self._make_checkin(self.emp1, "OUT", "2026-11-27 23:00:00", auto_closed=1)

        cols, data, msg, _ = checkin_summary_execute(frappe._dict({
            "start_date": "2026-11-26",
            "end_date": "2026-11-27",
            "company": TEST_COMPANY,
            "employee": self.emp1,
        }))
        by_date = {str(r["log_date"]): r for r in data}
        self.assertEqual(by_date["2026-11-26"]["status"], "Missing Check-out")
        self.assertEqual(by_date["2026-11-26"]["working_hours"], "-")
        self.assertEqual(by_date["2026-11-27"]["status"], "Completed")
        self.assertEqual(by_date["2026-11-27"]["check_out"], "18:10")
        self.assertEqual(by_date["2026-11-27"]["check_out_location"], LOC_2)
        self.assertEqual(by_date["2026-11-27"]["auto_closed"], "")

    def test_12_checkin_summary_mid_cycle_leaver_arrival_status_and_unregularized_filter(self):
        # emp_leaver worked 26 Nov (Missing Check-out, unregularized) and 27 Nov (Missing Check-out, regularized)
        self._make_checkin(self.emp_leaver, "IN", "2026-11-26 09:20:00", location=LOC_1)
        self._make_checkin(self.emp_leaver, "IN", "2026-11-27 09:05:00", location=LOC_1)
        ar = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp_leaver,
            "company": TEST_COMPANY,
            "from_date": "2026-11-27",
            "to_date": "2026-11-27",
            "reason": "Regularization",
            "custom_from_time": "09:05:00",
            "custom_to_time": "18:00:00",
            "explanation": "Regularized leaver day",
        })
        ar.flags.ignore_validate = True
        ar.insert(ignore_permissions=True)
        ar.db_set("workflow_state", "Approved")
        ar.db_set("docstatus", 1)

        _, all_data, _, _ = checkin_summary_execute(frappe._dict({
            "start_date": "2026-11-26",
            "end_date": "2026-11-27",
            "company": TEST_COMPANY,
            "employee": self.emp_leaver,
        }))
        self.assertEqual(len(all_data), 2)
        self.assertIn("Grace", all_data[0]["arrival_status"])

        _, unreg_data, _, _ = checkin_summary_execute(frappe._dict({
            "start_date": "2026-11-26",
            "end_date": "2026-11-27",
            "company": TEST_COMPANY,
            "employee": self.emp_leaver,
            "status": "Unregularized Anomalies",
        }))
        self.assertEqual([str(r["log_date"]) for r in unreg_data], ["2026-11-26"])

    def test_13_evening_shift_crossover_allow_checkout_after_end_time(self):
        ev_shift = "Evening Shift Test"
        if not frappe.db.exists("Shift Type", ev_shift):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": ev_shift,
                "start_time": "14:00:00",
                "end_time": "23:00:00",
                "begin_check_in_before_shift_start_time": 60,
                "allow_check_out_after_shift_end_time": 330,
            }).insert(ignore_permissions=True)

        sa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": self.emp1,
            "shift_type": ev_shift,
            "start_date": "2026-11-30",
            "end_date": "2026-12-01",
            "status": "Active",
        })
        sa.flags.ignore_validate = True
        sa.insert(ignore_permissions=True)
        sa.submit()

        ev_in = self._make_checkin(self.emp1, "IN", "2026-11-30 14:00:00", shift=ev_shift, location=LOC_1)
        ev_out_valid = self._make_checkin(self.emp1, "OUT", "2026-12-01 02:30:00", shift=ev_shift, location=LOC_1)
        ev_out_too_late = self._make_checkin(self.emp1, "OUT", "2026-12-01 05:00:00", shift=ev_shift, location=LOC_1)

        res = get_checkin_log(self.emp1, "2026-11-30")
        names = [l["name"] for l in res["logs"]]
        self.assertIn(ev_in.name, names)
        self.assertIn(ev_out_valid.name, names)
        self.assertNotIn(ev_out_too_late.name, names)

    def test_14_checkin_summary_arrival_checkout_attendance_labels(self):
        # 1. 2026-12-01: Missing Check-in + Regular Checkout -> Arrival: Missing In, Checkout: Regular (status Missing Check-in + check_out present)
        self._make_checkin(self.emp1, "OUT", "2026-12-01 18:00:00", shift=None, location=LOC_1)

        # 2. 2026-12-02: Late Check-in (09:45) with shift=None -> resolved from emp1 default_shift/Shift Assignment -> Late LOP, plus Half-Day LOP & Pending Regularization
        self._make_checkin(self.emp1, "IN", "2026-12-02 09:45:00", shift=None, location=LOC_1)
        self._make_checkin(self.emp1, "OUT", "2026-12-02 18:00:00", shift=None, location=LOC_1)
        self._make_att(self.emp1, "2026-12-02", status="Half Day", half_day_status="Present", custom_late_lop_applied=1)
        ar_pnd = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp1,
            "reason": "Regularization",
            "from_date": "2026-12-02",
            "to_date": "2026-12-02",
            "explanation": "Pending reg",
            "company": TEST_COMPANY,
        })
        ar_pnd.flags.ignore_validate = True
        ar_pnd.insert(ignore_permissions=True)

        # 3. 2026-12-03: Approved Regularization overrides prior late_lop flag
        self._make_checkin(self.emp1, "IN", "2026-12-03 09:50:00", shift=SHIFT_DAY, location=LOC_1)
        self._make_checkin(self.emp1, "OUT", "2026-12-03 18:00:00", shift=SHIFT_DAY, location=LOC_1)
        self._make_att(self.emp1, "2026-12-03", status="Present", custom_late_lop_applied=1)
        ar_app = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp1,
            "reason": "Regularization",
            "from_date": "2026-12-03",
            "to_date": "2026-12-03",
            "explanation": "Approved reg",
            "company": TEST_COMPANY,
        })
        ar_app.flags.ignore_validate = True
        ar_app.insert(ignore_permissions=True)
        ar_app.db_set("workflow_state", "Approved")
        ar_app.db_set("docstatus", 1)

        # 4. 2026-12-04: Unmarked + Pending Late In request -> Late In (Pending)
        self._make_checkin(self.emp1, "IN", "2026-12-04 09:20:00", shift=SHIFT_DAY, location=LOC_1)
        self._make_checkin(self.emp1, "OUT", "2026-12-04 18:00:00", shift=SHIFT_DAY, location=LOC_1)
        ar_li = frappe.get_doc({
            "doctype": "Attendance Request",
            "employee": self.emp1,
            "reason": "Late In",
            "from_date": "2026-12-04",
            "to_date": "2026-12-04",
            "explanation": "Late in pending",
            "company": TEST_COMPANY,
        })
        ar_li.flags.ignore_validate = True
        ar_li.insert(ignore_permissions=True)

        # 5. 2026-12-05: Auto-closed checkout + Missing Out LOP
        self._make_checkin(self.emp1, "IN", "2026-12-05 09:00:00", shift=SHIFT_DAY, location=LOC_1)
        self._make_checkin(self.emp1, "OUT", "2026-12-05 19:00:00", shift=SHIFT_DAY, auto_closed=1)
        self._make_att(self.emp1, "2026-12-05", status="Half Day", half_day_status="Present", custom_absent_due_to_missing_checkout=1)

        # 6. 2026-12-06: Paid Half-Day Leave + Grace Used
        self._make_checkin(self.emp1, "IN", "2026-12-06 09:20:00", shift=SHIFT_DAY, location=LOC_1)
        self._make_checkin(self.emp1, "OUT", "2026-12-06 14:00:00", shift=SHIFT_DAY, location=LOC_1)
        self._make_att(self.emp1, "2026-12-06", status="Half Day", half_day_status="Present", leave_type="Casual Leave", working_hours=5.0, custom_late_grace_used=1)

        cols, data, _, _ = checkin_summary_execute(frappe._dict({
            "start_date": "2026-12-01",
            "end_date": "2026-12-06",
            "company": TEST_COMPANY,
            "employee": self.emp1,
        }))
        col_widths = {c["fieldname"]: c["width"] for c in cols}
        self.assertNotIn("attendance_status", col_widths)

        by_date = {str(r["log_date"]): r for r in data}
        self.assertNotIn("attendance_status", by_date["2026-12-01"])
        self.assertEqual(by_date["2026-12-01"]["arrival_status"], "Missing In")
        self.assertEqual(by_date["2026-12-01"]["status"], "Missing Check-in")
        self.assertEqual(by_date["2026-12-01"]["check_out"], "18:00")

        self.assertEqual(by_date["2026-12-02"]["arrival_status"], "Late LOP")
        self.assertEqual(by_date["2026-12-03"]["arrival_status"], "Regularized")
        self.assertEqual(by_date["2026-12-05"]["auto_closed"], "AUTO")
        self.assertEqual(by_date["2026-12-06"]["arrival_status"], "Grace Used")

        _, _, c_msg, _ = self._run_consolidated()
        self.assertNotIn("_Test", c_msg)
        self.assertIn("HD/LOP", c_msg)
        self.assertNotIn("HD/A", c_msg)

    def test_15_report_edge_cases_payable_future_cap_night_arrival_and_not_checked_in(self):
        from frappe.utils import add_days, today

        # 1. Future dates in cycle must NOT inflate Payable Days
        future_end = str(add_days(today(), 5))
        _, c_data, _, _ = self._run_consolidated(
            employee=self.emp1,
            from_date=str(add_days(today(), -2)),
            to_date=future_end,
        )
        c_row = next(r for r in c_data if r.get("employee") == self.emp1)
        self.assertLessEqual(c_row["payable_days"], 3.0)

        # 2. Employee with ONLY an OUT punch (no IN) on 2026-12-01 still appears in Not Checked In
        self._make_checkin(self.emp1, "OUT", "2026-12-01 18:00:00", location=LOC_1)
        _, nci_data, _, _ = checkin_summary_execute(frappe._dict({
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "company": TEST_COMPANY,
            "employee": self.emp1,
            "status": "Not Checked In",
        }))
        self.assertTrue(any(r["employee"] == self.emp1 for r in nci_data))

        # 3. Present Attendance with 0 grace/LOP flags stays On Time
        self._make_checkin(self.emp1, "IN", "2026-12-02 09:20:00", shift=SHIFT_DAY, location=LOC_1)
        self._make_checkin(self.emp1, "OUT", "2026-12-02 18:00:00", shift=SHIFT_DAY, location=LOC_1)
        self._make_att(self.emp1, "2026-12-02", status="Present", custom_late_grace_used=0, custom_late_lop_applied=0)
        _, cs_data, _, _ = checkin_summary_execute(frappe._dict({
            "start_date": "2026-12-02",
            "end_date": "2026-12-02",
            "company": TEST_COMPANY,
            "employee": self.emp1,
        }))
        self.assertEqual(cs_data[0]["arrival_status"], "On Time")
