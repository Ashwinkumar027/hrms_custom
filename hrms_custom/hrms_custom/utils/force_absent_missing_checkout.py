import time
from datetime import timedelta
import frappe
from frappe.utils import add_days, get_datetime, getdate, nowdate

from hrms_custom.hrms_custom.utils.attendance_request_guard import (
    get_default_lwp_leave_type,
    has_full_day_request,
    has_full_day_request_for_date,
)
from hrms_custom.tasks.auto_close_stale_checkins import compute_shift_checkout_cutoff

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
        try:
            if _evaluate_attendance_row(att, commit=True):
                corrected += 1
        except Exception:
            frappe.log_error(
                title=f"{LOG_PREFIX} Failed for {att.name}",
                message=frappe.get_traceback(),
            )

    frappe.db.commit()
    _log(f"Done - checked {len(candidates)}, corrected {corrected} to Half Day LOP.")


def reconcile_missing_checkout_for_employee_date(
    employee, attendance_date, attendance_name=None, commit=False
):
    """Single source of truth for reconciling an Attendance row whose checkout
    was auto-closed (custom_auto_closed = 1). Safe to invoke inline from
    CustomShiftType._process() or auto_close_stale_checkins."""
    if not employee or not attendance_date:
        return False

    filters = {
        "employee": employee,
        "attendance_date": getdate(attendance_date),
        "docstatus": 1,
        "status": ["in", ["Present", "Half Day", "Absent"]],
        "custom_absent_due_to_missing_checkout": ["!=", 1],
    }
    if attendance_name:
        filters["name"] = attendance_name

    atts = frappe.get_all(
        "Attendance",
        filters=filters,
        fields=[
            "name",
            "employee",
            "employee_name",
            "attendance_date",
            "status",
            "in_time",
            "out_time",
            "working_hours",
            "leave_application",
            "shift",
        ],
        order_by="creation desc, name desc",
        limit=1,
    )
    if not atts:
        return False

    return _evaluate_attendance_row(atts[0], commit=commit)


def _should_skip_attendance(att):
    if has_full_day_request(att.name) or has_full_day_request_for_date(att.employee, att.attendance_date):
        return True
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
            return True
    return False


def _evaluate_attendance_row(att, commit=True):
    if _should_skip_attendance(att):
        return False

    auto_out = None
    is_auto = _last_checkout_was_auto_closed(att.name)
    if not is_auto and att.get("status") in ("Absent", "Present", "Half Day"):
        auto_out = _find_unlinked_auto_closed_out(att)
        is_auto = bool(auto_out)
    if not is_auto:
        return False

    if auto_out:
        return bool(_force_absent(att, auto_out=auto_out, commit=commit))
    if commit:
        return bool(_force_absent(att))
    return bool(_force_absent(att, commit=False))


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


def _get_unlinked_search_window(att):
    att_date = getdate(att.get("attendance_date"))
    win_start = get_datetime(att.get("in_time")) if att.get("in_time") else get_datetime(f"{att_date} 00:00:00")
    win_end = get_datetime(f"{add_days(att_date, 1)} 12:00:00")

    if att.get("shift"):
        shift = frappe.db.get_value(
            "Shift Type",
            att.get("shift"),
            ["start_time", "end_time", "allow_check_out_after_shift_end_time"],
            as_dict=True,
        )
        if shift and shift.start_time is not None and shift.end_time is not None:
            cutoff = compute_shift_checkout_cutoff(
                f"{att_date} {shift.start_time}",
                shift,
                shift_start=f"{att_date} {shift.start_time}",
            )
            cutoff_plus = cutoff + timedelta(hours=1)
            if cutoff_plus > win_end:
                win_end = cutoff_plus

    return win_start, win_end


def _find_unlinked_auto_closed_out(att):
    if att.get("out_time"):
        return None

    att_date = getdate(att.get("attendance_date"))
    win_start, win_end = _get_unlinked_search_window(att)

    outs = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": att.get("employee"),
            "log_type": "OUT",
            "time": ["between", [win_start, win_end]],
        },
        fields=["name", "custom_auto_closed", "time", "attendance", "shift_start"],
        order_by="time desc, creation desc, name desc",
    )

    # Filter to OUTs belonging to this shift occurrence (matching shift_start when set)
    matching_outs = [
        o for o in outs
        if not o.get("shift_start") or getdate(o.get("shift_start")) == att_date
    ]
    if not matching_outs:
        return None

    latest_out = matching_outs[0]
    if latest_out.get("attendance") or not cint_safe(latest_out.get("custom_auto_closed")):
        return None

    # Require an actual non-auto-closed IN punch on that day/shift if att.in_time wasn't stamped
    if not att.get("in_time"):
        in_rows = frappe.get_all(
            "Employee Checkin",
            filters={
                "employee": att.get("employee"),
                "log_type": "IN",
                "custom_auto_closed": 0,
                "offshift": 0,
                "time": ["between", [win_start, latest_out.get("time")]],
            },
            fields=["name", "time", "attendance", "shift_start"],
            order_by="time asc, creation asc",
            limit=1,
        )
        matching_ins = [
            i for i in in_rows
            if (not i.get("attendance") or i.get("attendance") == att.get("name"))
            and (not i.get("shift_start") or getdate(i.get("shift_start")) == att_date)
        ]
        if not matching_ins:
            return None
        latest_out["in_checkin_name"] = matching_ins[0].get("name")
        latest_out["in_checkin_time"] = matching_ins[0].get("time")

    return latest_out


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


def _force_absent(att, max_retries=3, auto_out=None, commit=True):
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
            resolved_in_time = att.get("in_time")
            if not resolved_in_time and auto_out and auto_out.get("in_checkin_time"):
                resolved_in_time = auto_out.get("in_checkin_time")
                extra_fields["in_time"] = resolved_in_time
            resolved_out_time = att.get("out_time")
            if not resolved_out_time:
                if auto_out and auto_out.get("time"):
                    resolved_out_time = auto_out.get("time")
                else:
                    linked_out_time = frappe.db.get_value(
                        "Employee Checkin",
                        {"attendance": att.name, "log_type": "OUT", "custom_auto_closed": 1},
                        "time",
                        order_by="time desc, creation desc",
                    )
                    if linked_out_time:
                        resolved_out_time = linked_out_time
                if resolved_out_time:
                    extra_fields["out_time"] = resolved_out_time
            if resolved_out_time and resolved_in_time and not att.get("out_time"):
                extra_fields["working_hours"] = round(
                    max((get_datetime(resolved_out_time) - get_datetime(resolved_in_time)).total_seconds() / 3600.0, 0.0),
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
                        "leave_type": get_default_lwp_leave_type(),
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
                frappe.db.set_value(
                    "Employee Checkin",
                    auto_out["name"],
                    {"attendance": att.name, "skip_auto_attendance": 0},
                    update_modified=False,
                )
            if auto_out and auto_out.get("in_checkin_name"):
                frappe.db.set_value(
                    "Employee Checkin",
                    auto_out["in_checkin_name"],
                    {"attendance": att.name, "skip_auto_attendance": 0},
                    update_modified=False,
                )
            if commit:
                frappe.db.commit()
            return True
        except Exception as exc:
            if not _is_deadlock_error(exc) or attempt >= max_retries:
                raise
            if commit:
                frappe.db.rollback()
            time.sleep(0.05 * attempt)


def _log(msg):
    frappe.logger("force_absent_missing_checkout").info(f"{LOG_PREFIX} {msg}")
