import frappe
from frappe.utils import add_months, getdate, nowdate

from hrms_custom.hrms_custom.utils.late_lop_engine import get_current_cycle_dates, rejudge_cycle_report


def get_previous_cycle_dates(reference_date=None):
    cur_start, _ = get_current_cycle_dates(reference_date or nowdate())
    prev_end = getdate(add_months(cur_start, 0))
    # Previous cycle ends on the 25th before cur_start (cur_start is 26th)
    prev_start = add_months(cur_start, -1)
    prev_end = cur_start.replace(day=25)
    return prev_start, prev_end


def run_stage3_diagnostics(cycle_start=None, cycle_end=None, apply=False):
    """System Console / CLI diagnostic for:
    1. Previous payroll cycle coverage by late_lop_engine (dry-run rejudge_cycle_report).
    2. Consecutive Double-IN check-in anomalies (excluding custom_auto_closed OUTs).
    3. Attendance rows marked custom_absent_due_to_missing_checkout=1 despite an approved Attendance Request.
    4. Approved Attendance Requests missing attendance_request or custom_attendance_request on Attendance
       (backfilled only when apply=True).
    """
    if not cycle_start or not cycle_end:
        cycle_start, cycle_end = get_previous_cycle_dates()
    else:
        cycle_start = getdate(cycle_start)
        cycle_end = getdate(cycle_end)

    report = rejudge_cycle_report(cycle_start=cycle_start, cycle_end=cycle_end, apply=False)

    double_in_days = frappe.db.sql(
        """
        SELECT employee, DATE(time) AS dt, COUNT(*) AS in_count
        FROM `tabEmployee Checkin`
        WHERE log_type = 'IN' AND time >= %s
        GROUP BY employee, DATE(time)
        HAVING in_count > 1
        ORDER BY dt DESC, employee ASC
        LIMIT 100
        """,
        (str(cycle_start),),
        as_dict=True,
    )

    force_absent_on_approved = frappe.db.sql(
        """
        SELECT ar.name AS req, ar.employee, ar.reason, ar.from_date, ar.to_date,
               att.name AS att, att.status, att.custom_absent_due_to_missing_checkout
        FROM `tabAttendance Request` ar
        JOIN `tabAttendance` att
          ON att.employee = ar.employee
         AND att.attendance_date BETWEEN ar.from_date AND ar.to_date
         AND att.docstatus = 1
        WHERE ar.docstatus = 1
          AND att.custom_absent_due_to_missing_checkout = 1
          AND att.status NOT IN ('Present', 'Work From Home')
        ORDER BY ar.from_date DESC
        LIMIT 100
        """,
        as_dict=True,
    )

    missing_links = frappe.db.sql(
        """
        SELECT ar.name AS req, ar.employee, ar.reason, ar.from_date,
               att.name AS att, att.status, att.attendance_request, att.custom_attendance_request
        FROM `tabAttendance Request` ar
        JOIN `tabAttendance` att
          ON att.employee = ar.employee
         AND att.attendance_date BETWEEN ar.from_date AND ar.to_date
         AND att.docstatus = 1
        WHERE ar.docstatus = 1
          AND IFNULL(att.attendance_request, '') = ''
        ORDER BY ar.from_date DESC
        LIMIT 200
        """,
        as_dict=True,
    )

    backfilled = 0
    if apply and missing_links:
        att_meta = frappe.get_meta("Attendance")
        for row in missing_links:
            upd = {}
            if not row.attendance_request and att_meta.has_field("attendance_request"):
                upd["attendance_request"] = row.req
            if not row.custom_attendance_request and att_meta.has_field("custom_attendance_request"):
                upd["custom_attendance_request"] = row.req
            if upd:
                frappe.db.set_value("Attendance", row.att, upd, update_modified=True)
                backfilled += 1

    return {
        "previous_cycle": {
            "cycle_start": str(cycle_start),
            "cycle_end": str(cycle_end),
            "totals": report.get("totals", {}),
        },
        "double_in_days": double_in_days,
        "force_absent_on_approved_requests": force_absent_on_approved,
        "missing_attendance_request_links": missing_links,
        "backfilled_links": backfilled,
    }
