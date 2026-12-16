import time
import frappe
from frappe.utils import add_days, flt, get_datetime, getdate, nowdate

from hrms_custom.hrms_custom.utils.attendance_request_guard import (
    has_full_day_request,
    has_full_day_request_for_date,
)

LOG_PREFIX = "[ForceAbsentMissingCheckout]"
ABSENT_REASON = "Missing final checkout (auto-closed by scheduler)"
DEFAULT_LOOKBACK_DAYS = 45


def execute(since_date=None):
    today = getdate(nowdate())
    lower_bound = getdate(since_date) if since_date else add_days(today, -DEFAULT_LOOKBACK_DAYS)
    yesterday = add_days(today, -1)

    if lower_bound > yesterday:
        _log("No candidates found (lower_bound > yesterday).")
        return

    candidates = frappe.get_all(
        "Attendance",
        filters={
            "docstatus": 1,
            "attendance_date": ["between", [lower_bound, yesterday]],
            "status": ["in", ["Present", "Half Day", "Absent"]],
            "custom_absent_due_to_missing_checkout": ["!=", 1],
        },
        fields=["name", "employee", "employee_name", "attendance_date", "status", "in_time", "out_time", "working_hours", "leave_application", "shift"],
        order_by="employee asc, attendance_date asc, name asc",
    )

    if not candidates:
        _log("No candidates found.")
        return

    corrected = 0

    for att in candidates:
        if has_full_day_request(att.name) or has_full_day_request_for_date(att.employee, att.attendance_date):
            continue
        if att.get("leave_application"):
            la = frappe.db.get_value(
                "Leave Application",
                att.leave_application,
                ["docstatus", "status", "from_date", "to_date"],
                as_dict=True,
            )
            if (
                la
                and la.docstatus == 1
                and la.status == "Approved"
                and getdate(la.from_date) <= getdate(att.attendance_date) <= getdate(la.to_date)
            ):
                continue
        try:
            auto_out = None
            is_auto = _last_checkout_was_auto_closed(att.name)
            if not is_auto and att.get("status") == "Absent":
                auto_out = _find_unlinked_auto_closed_out(att)
                is_auto = bool(auto_out)
            if is_auto:
                ok = _force_absent(att, auto_out=auto_out) if auto_out else _force_absent(att)
                if ok:
                    corrected += 1
        except Exception:
            frappe.log_error(
                title=f"{LOG_PREFIX} Failed for {att.name}",
                message=frappe.get_traceback(),
            )

    frappe.db.commit()
    _log(f"Done - checked {len(candidates)}, corrected {corrected} to Half Day LOP.")


def _last_checkout_was_auto_closed(attendance_name):
    last_out = frappe.get_all(
        "Employee Checkin",
        filters={"attendance": attendance_name, "log_type": "OUT"},
        fields=["name", "custom_auto_closed"],
        order_by="time desc, creation desc, name desc",
        limit_page_length=1,
    )

    if not last_out:
        return False

    return bool(cint_safe(last_out[0].custom_auto_closed))


def _find_unlinked_auto_closed_out(att):
    if not att.get("in_time") or att.get("out_time"):
        return None
    in_dt = get_datetime(att.get("in_time"))
    win_end = f"{add_days(getdate(att.get('attendance_date')), 1)} 12:00:00"
    unlinked_outs = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": att.get("employee"),
            "log_type": "OUT",
            "time": ["between", [in_dt, win_end]],
        },
        fields=["name", "custom_auto_closed", "time", "attendance", "shift_start"],
        order_by="time desc, creation desc, name desc",
        limit_page_length=1,
    )
    if unlinked_outs:
        o = unlinked_outs[0]
        if not o.get("attendance") and cint_safe(o.get("custom_auto_closed")):
            if not o.get("shift_start") or getdate(o.get("shift_start")) == getdate(att.get("attendance_date")):
                return o
    return None


def cint_safe(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _is_deadlock_error(exc):
    if isinstance(exc, frappe.QueryDeadlockError):
        return True
    args = getattr(exc, "args", ())
    return bool(args and args[0] == 1213)


def _is_holiday_or_weekly_off(employee, att_date, shift=None):
    """Return True if att_date is a Weekly Off or Mandatory Holiday for the employee/shift."""
    d = getdate(att_date)
    hl = None
    if shift:
        hl = frappe.db.get_value("Shift Type", shift, "holiday_list")
    if not hl:
        try:
            from hrms.hr.utils import get_holiday_list_for_employee
            hl = get_holiday_list_for_employee(employee, raise_exception=False, as_on=d)
        except Exception:
            hl = frappe.db.get_value("Employee", employee, "holiday_list")
    if not hl:
        comp = frappe.db.get_value("Employee", employee, "company")
        if comp:
            hl = frappe.db.get_value("Company", comp, "default_holiday_list")
    if not hl:
        return False
    return bool(frappe.db.exists("Holiday", {"parent": hl, "holiday_date": d}))


def _force_absent(att, max_retries=3, auto_out=None):
    is_holiday = _is_holiday_or_weekly_off(att.employee, att.attendance_date, att.get("shift"))
    for attempt in range(1, max_retries + 1):
        try:
            _locked = frappe.db.sql(
                "SELECT docstatus FROM `tabAttendance` WHERE name=%s FOR UPDATE",
                att.name,
            )
            current_docstatus = _locked[0][0] if _locked else None
            if current_docstatus != 1:
                _log(f"Skipped {att.name} - docstatus changed to {current_docstatus} before update")
                return False

            extra_fields = {}
            if auto_out and att.get("in_time") and not att.get("out_time"):
                extra_fields["out_time"] = auto_out.get("time")
                extra_fields["working_hours"] = round(
                    max((get_datetime(auto_out.get("time")) - get_datetime(att.get("in_time"))).total_seconds() / 3600.0, 0.0),
                    2,
                )

            if is_holiday:
                # On Weekly Off / Holiday, flag missing checkout (blocks Comp-Off until regularized)
                # without charging a 0.5 Loss of Pay salary deduction.
                frappe.db.set_value(
                    "Attendance",
                    att.name,
                    {
                        **extra_fields,
                        "custom_absent_due_to_missing_checkout": 1,
                        "custom_absent_reason": ABSENT_REASON,
                    },
                    update_modified=True,
                )
            else:
                frappe.db.set_value(
                    "Attendance",
                    att.name,
                    {
                        **extra_fields,
                        "status": "Half Day",
                        "half_day_status": "Absent",
                        "leave_type": "Loss of Pay",
                        "late_entry": 0,
                        "early_exit": 0,
                        "custom_absent_due_to_missing_checkout": 1,
                        "custom_absent_reason": ABSENT_REASON,
                        "custom_late_lop_applied": 0,
                        "custom_late_grace_used": 0,
                    },
                    update_modified=True,
                )
            if auto_out and auto_out.get("name"):
                frappe.db.set_value("Employee Checkin", auto_out["name"], "attendance", att.name, update_modified=False)
            frappe.db.commit()
            return True
        except Exception as exc:
            if not _is_deadlock_error(exc) or attempt >= max_retries:
                raise
            frappe.db.rollback()
            time.sleep(0.05 * attempt)


def _log(msg):
    frappe.logger("force_absent_missing_checkout").info(f"{LOG_PREFIX} {msg}")
