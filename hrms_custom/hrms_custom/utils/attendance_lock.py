"""
Locks direct Attendance edits for any date on/before the most recently
closed payroll period (26th-25th), once that period's 26th 11:00 AM passes.

Leave Application: blocked on validate and before_submit for non-HR-Manager.
Attendance Request: blocked on validate and before_submit for non-HR-Manager.
Attendance: blocked on validate and before_cancel for non-HR-roles (HR Manager, HR User, System Manager).
All three share the same _get_lock_threshold() helper.
"""
from contextlib import contextmanager
from datetime import date, datetime
import frappe
from frappe import _
from frappe.utils import getdate, now_datetime

HR_ROLES = {"HR Manager", "HR User", "System Manager"}
LOCK_HOUR = 13


@contextmanager
def bypass_attendance_lock_for_approval():
    prev = getattr(frappe.flags, "in_attendance_approval", False)
    frappe.flags.in_attendance_approval = True
    try:
        yield
    finally:
        frappe.flags.in_attendance_approval = prev


def check_attendance_lock(doc, method=None):
    if getattr(frappe.flags, "in_attendance_approval", False):
        return

    if _has_hr_role():
        return

    threshold = _get_lock_threshold()
    if threshold is None:
        return

    if getdate(doc.attendance_date) <= threshold:
        frappe.throw(
            _(
                "Attendance for <b>{0}</b> cannot be modified directly. "
                "The payroll period ending <b>{1}</b> is locked. "
                "Please contact HR."
            ).format(doc.attendance_date, threshold.strftime("%d-%b-%Y")),
            title=_("Attendance Period Locked"),
        )


def _get_lock_threshold():
    """Returns the latest period-end (25th) date that is already locked,
    or None if no period is locked yet."""
    today_dt = now_datetime()
    today = today_dt.date()

    this_month_end = date(today.year, today.month, 25)
    lock_activation = datetime(today.year, today.month, 26, LOCK_HOUR, 0, 0)

    if today_dt >= lock_activation:
        return this_month_end

    # not yet locked this month -> previous period is the locked one
    if today.month == 1:
        prev_year, prev_month = today.year - 1, 12
    else:
        prev_year, prev_month = today.year, today.month - 1
    return date(prev_year, prev_month, 25)


def _has_hr_role():
    return bool(set(frappe.get_roles(frappe.session.user)) & HR_ROLES)


def _has_hr_manager_role():
    return "HR Manager" in frappe.get_roles(frappe.session.user)


def _is_inserting(doc):
    return bool(doc.is_new() or getattr(doc.flags, "in_insert", False))


def _check_request_period_lock(doc, doctype_label, from_field, to_field, status_field, method=None):
    if _has_hr_manager_role() or frappe.session.user == "Administrator":
        return

    is_insert = _is_inserting(doc)
    date_or_emp_changed = (
        doc.has_value_changed("employee")
        or doc.has_value_changed(from_field)
        or doc.has_value_changed(to_field)
    )
    if not is_insert and getattr(doc, status_field, None) in ("Rejected", "Cancelled") and not date_or_emp_changed:
        return

    if not (is_insert or date_or_emp_changed):
        return

    threshold = _get_lock_threshold()
    if threshold is None:
        return

    raw_from = getattr(doc, from_field, None)
    raw_to = getattr(doc, to_field, None) or raw_from
    if not raw_from:
        return
    from_d = getdate(raw_from)
    end_d = getdate(raw_to)
    if end_d <= threshold or from_d <= threshold:
        threshold_str = threshold.strftime("%d-%b-%Y")
        if from_d == end_d:
            msg = _(
                "{0} for <b>{1}</b> cannot be submitted. "
                "Dates on or before <b>{2}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(doctype_label, from_d.strftime("%d-%b-%Y"), threshold_str)
        else:
            msg = _(
                "{0} for <b>{1}</b> to <b>{2}</b> cannot be submitted. "
                "Dates on or before <b>{3}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(doctype_label, from_d.strftime("%d-%b-%Y"), end_d.strftime("%d-%b-%Y"), threshold_str)
        frappe.throw(msg, title=_("Payroll Period Locked"))


def _check_request_cancel_lock(doc, doctype_label, from_field, to_field):
    if _has_hr_manager_role() or frappe.session.user == "Administrator":
        return
    threshold = _get_lock_threshold()
    if threshold is None:
        return
    raw_from = getattr(doc, from_field, None)
    raw_to = getattr(doc, to_field, None) or raw_from
    if not raw_from:
        return
    from_d = getdate(raw_from)
    end_d = getdate(raw_to)
    if end_d <= threshold or from_d <= threshold:
        threshold_str = threshold.strftime("%d-%b-%Y")
        frappe.throw(
            _(
                "{0} covering <b>{1}</b> to <b>{2}</b> cannot be cancelled. "
                "Dates on or before <b>{3}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(doctype_label, from_d.strftime("%d-%b-%Y"), end_d.strftime("%d-%b-%Y"), threshold_str),
            title=_("Payroll Period Locked"),
        )


def check_leave_application_lock(doc, method=None):
    _check_request_period_lock(doc, "Leave Application", "from_date", "to_date", "status", method=method)


def check_compensatory_leave_request_lock(doc, method=None):
    _check_request_period_lock(doc, "Compensatory Leave Request", "work_from_date", "work_end_date", "custom_status", method=method)


def check_attendance_request_lock(doc, method=None):
    _check_request_period_lock(doc, "Attendance Request", "from_date", "to_date", "workflow_state", method=method)


def check_leave_application_cancel_lock(doc, method=None):
    _check_request_cancel_lock(doc, "Leave Application", "from_date", "to_date")


def check_attendance_request_cancel_lock(doc, method=None):
    _check_request_cancel_lock(doc, "Attendance Request", "from_date", "to_date")


def check_compensatory_leave_request_cancel_lock(doc, method=None):
    _check_request_cancel_lock(doc, "Compensatory Leave Request", "work_from_date", "work_end_date")
