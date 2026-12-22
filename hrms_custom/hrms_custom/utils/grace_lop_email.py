import frappe
from frappe.utils import add_days, cint, format_time, getdate, today

from hrms_custom.hrms_custom.utils.late_lop_engine import (
    _compute_minutes_late,
    get_approved_on_duty_requests,
    get_current_cycle_dates,
)
from hrms_custom.hrms_custom.utils.late_lop_processor import _get_shift_config
from hrms_custom.utils.email_utils import get_hr_sender

LOG_PREFIX = "[GraceLOPEmail]"


def send_grace_lop_emails_for_yesterday():
    yesterday = getdate(add_days(today(), -1))
    return send_grace_lop_emails(attendance_date=yesterday)


def send_grace_lop_emails(attendance_date=None, employee=None, dry_run=False):
    if not cint(frappe.db.get_single_value("HR Settings", "custom_enable_grace_lop_email")):
        return {"skipped_reason": "disabled_in_hr_settings"}

    target_date = getdate(attendance_date or add_days(today(), -1))
    start_date = frappe.db.get_single_value("HR Settings", "custom_grace_lop_email_start_date")
    if start_date and target_date < getdate(start_date):
        return {"skipped_reason": "before_start_date"}

    result = {
        "attendance_date": str(target_date),
        "dry_run": bool(dry_run),
        "checked": 0,
        "queued": 0,
        "skipped": 0,
        "employees": [],
    }

    filters = {
        "docstatus": 1,
        "attendance_date": target_date,
        "out_time": ["is", "set"],
        "leave_application": ["is", "not set"],
        "custom_absent_due_to_missing_checkout": ["!=", 1],
    }
    if employee:
        filters["employee"] = employee

    rows = frappe.get_all(
        "Attendance",
        filters=filters,
        or_filters=[
            ["custom_late_grace_used", "=", 1],
            ["custom_late_lop_applied", "=", 1],
        ],
        fields=[
            "name",
            "employee",
            "employee_name",
            "attendance_date",
            "status",
            "shift",
            "in_time",
            "out_time",
            "custom_late_grace_used",
            "custom_late_lop_applied",
        ],
        order_by="employee asc",
    )

    cycle_start, cycle_end = get_current_cycle_dates(target_date)

    for att in rows:
        result["checked"] += 1
        if not att.out_time:
            result["skipped"] += 1
            continue

        emp = frappe.db.get_value(
            "Employee",
            att.employee,
            ["name", "employee_name", "company_email", "prefered_email", "prefered_contact_email", "personal_email", "user_id"],
            as_dict=True,
        )
        if not emp:
            result["skipped"] += 1
            continue

        recipient = _get_employee_email(emp)
        if not recipient:
            result["skipped"] += 1
            continue

        if _already_queued(att.employee, target_date):
            result["skipped"] += 1
            continue

        shift_cfg = _get_shift_config(att.shift, att.employee, target_date)
        max_grace = cint(shift_cfg.grace_days) if shift_cfg else 5
        grace_time_limit = cint(shift_cfg.grace_time_limit) if shift_cfg else 0
        on_duty_requests = get_approved_on_duty_requests(att.employee, target_date, target_date)
        minutes_late = _compute_minutes_late(att, shift_cfg, on_duty_requests) if shift_cfg else None

        grace_dates = frappe.get_all(
            "Attendance",
            filters={
                "employee": att.employee,
                "docstatus": 1,
                "custom_late_grace_used": 1,
                "attendance_date": ["between", [cycle_start, target_date]],
            },
            pluck="attendance_date",
            order_by="attendance_date asc",
        )

        subject, body = _build_email(
            emp=emp,
            att=att,
            target_date=target_date,
            max_grace=max_grace,
            grace_time_limit=grace_time_limit,
            minutes_late=minutes_late,
            grace_dates=grace_dates,
        )

        result["employees"].append(
            {
                "employee": att.employee,
                "email": recipient,
                "subject": subject,
            }
        )

        if not dry_run:
            frappe.sendmail(
                recipients=[recipient],
                subject=subject,
                message=body,
                reference_doctype="Employee",
                reference_name=att.employee,
                sender=get_hr_sender(),
            )

        result["queued"] += 1

    return result


def _dedupe_marker(employee, target_date):
    return f"LateAttendanceNotice|{employee}|{target_date}"


def _already_queued(employee, target_date):
    marker = _dedupe_marker(employee, target_date)
    escaped = marker.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return bool(
        frappe.db.exists(
            "Email Queue",
            {
                "reference_doctype": "Employee",
                "reference_name": employee,
                "message": ["like", f"%{escaped}%"],
            },
        )
    )


def _get_employee_email(emp):
    return (
        emp.company_email
        or emp.prefered_email
        or emp.prefered_contact_email
        or emp.personal_email
        or (frappe.db.get_value("User", emp.user_id, "email") if emp.user_id else None)
    )


def _build_email(emp, att, target_date, max_grace, grace_time_limit, minutes_late, grace_dates):
    date_str = target_date.strftime("%d-%m-%Y")
    in_str = format_time(att.in_time) if att.in_time else "—"
    used_count = len(grace_dates)
    remaining = max(0, max_grace - used_count)
    marker = _dedupe_marker(emp.name, target_date)
    emp_name = emp.employee_name or emp.name

    if cint(att.custom_late_grace_used) == 1:
        subject = f"Late Entry Grace Used ({used_count} / {max_grace}) — {date_str}"
        detail = (
            f"<p>You checked in late on <b>{date_str}</b> at <b>{in_str}</b>. "
            f"<b>1 grace day</b> has been consumed for this payroll cycle.</p>"
            f"<p><b>Grace Days Used:</b> {used_count} / {max_grace}<br>"
            f"<b>Remaining Grace Days:</b> {remaining}</p>"
        )
    elif minutes_late is not None and grace_time_limit > 0 and minutes_late >= grace_time_limit:
        subject = f"Half Day LOP Applied (Late Beyond Time Limit) — {date_str}"
        detail = (
            f"<p>You checked in on <b>{date_str}</b> at <b>{in_str}</b>, which exceeded the "
            f"Late Entry Grace Day Time Limit ({grace_time_limit} minutes). "
            f"Your attendance for <b>{date_str}</b> has been marked as <b>Half Day (Loss of Pay)</b>.</p>"
        )
    else:
        subject = f"Half Day LOP Applied (Grace Days Exhausted) — {date_str}"
        grace_list = ", ".join(getdate(d).strftime("%d-%m-%Y") for d in grace_dates) or "None"
        detail = (
            f"<p>You checked in late on <b>{date_str}</b> at <b>{in_str}</b>. "
            f"All <b>{max_grace}</b> grace days for this payroll cycle have already been exhausted, "
            f"so your attendance for <b>{date_str}</b> has been marked as <b>Half Day (Loss of Pay)</b>.</p>"
            f"<p><b>Dates that used grace ({used_count} / {max_grace}):</b> {grace_list}</p>"
        )

    body = (
        f"<p>Dear {emp_name},</p>"
        f"{detail}"
        f"<p>If you have a valid reason, please submit an Attendance Request (Permission / Regularization) as applicable.</p>"
        f"<p>Regards,<br>HR Team</p>"
        f"<!-- {marker} -->"
    )
    return subject, body
