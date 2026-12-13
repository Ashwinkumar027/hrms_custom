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
LOCK_HOUR = 11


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


def check_leave_application_lock(doc, method=None):
    if _has_hr_manager_role():
        return
    if getattr(doc, "status", None) in ("Rejected", "Cancelled"):
        return
    if not (
        doc.docstatus == 0
        and (
            doc.is_new()
            or doc.has_value_changed("employee")
            or doc.has_value_changed("from_date")
            or doc.has_value_changed("to_date")
        )
    ):
        return
    threshold = _get_lock_threshold()
    if threshold is None:
        return
    if getdate(doc.to_date) <= threshold or getdate(doc.from_date) <= threshold:
        threshold_str = threshold.strftime("%d-%b-%Y")
        if getdate(doc.from_date) == getdate(doc.to_date):
            date_str = getdate(doc.from_date).strftime("%d-%b-%Y")
            msg = _(
                "Leave Application for <b>{0}</b> cannot be submitted. "
                "Dates on or before <b>{1}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(date_str, threshold_str)
        else:
            from_str = getdate(doc.from_date).strftime("%d-%b-%Y")
            to_str = getdate(doc.to_date).strftime("%d-%b-%Y")
            msg = _(
                "Leave Application for <b>{0}</b> to <b>{1}</b> cannot be submitted. "
                "Dates on or before <b>{2}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(from_str, to_str, threshold_str)
        frappe.throw(msg, title=_("Payroll Period Locked"))


def check_compensatory_leave_request_lock(doc, method=None):
    if _has_hr_manager_role():
        return
    if getattr(doc, "custom_status", None) in ("Rejected", "Cancelled"):
        return
    if not (
        doc.docstatus == 0
        and (
            doc.is_new()
            or doc.has_value_changed("employee")
            or doc.has_value_changed("work_from_date")
            or doc.has_value_changed("work_end_date")
        )
    ):
        return
    threshold = _get_lock_threshold()
    if threshold is None:
        return
    from_d = getdate(doc.work_from_date)
    end_d = getdate(doc.work_end_date or doc.work_from_date)
    if end_d <= threshold or from_d <= threshold:
        threshold_str = threshold.strftime("%d-%b-%Y")
        if from_d == end_d:
            date_str = from_d.strftime("%d-%b-%Y")
            msg = _(
                "Compensatory Leave Request for <b>{0}</b> cannot be submitted. "
                "Dates on or before <b>{1}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(date_str, threshold_str)
        else:
            msg = _(
                "Compensatory Leave Request for <b>{0}</b> to <b>{1}</b> cannot be submitted. "
                "Dates on or before <b>{2}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(from_d.strftime("%d-%b-%Y"), end_d.strftime("%d-%b-%Y"), threshold_str)
        frappe.throw(msg, title=_("Payroll Period Locked"))


def check_attendance_request_lock(doc, method=None):
    if _has_hr_manager_role():
        return
    if getattr(doc, "workflow_state", None) in ("Rejected", "Cancelled"):
        return
    if not (
        doc.docstatus == 0
        and (
            doc.is_new()
            or doc.has_value_changed("employee")
            or doc.has_value_changed("from_date")
            or doc.has_value_changed("to_date")
        )
    ):
        return
    threshold = _get_lock_threshold()
    if threshold is None:
        return
    if getdate(doc.to_date) <= threshold or getdate(doc.from_date) <= threshold:
        threshold_str = threshold.strftime("%d-%b-%Y")
        if getdate(doc.from_date) == getdate(doc.to_date):
            date_str = getdate(doc.from_date).strftime("%d-%b-%Y")
            msg = _(
                "Attendance Request for <b>{0}</b> cannot be submitted. "
                "Dates on or before <b>{1}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(date_str, threshold_str)
        else:
            from_str = getdate(doc.from_date).strftime("%d-%b-%Y")
            to_str = getdate(doc.to_date).strftime("%d-%b-%Y")
            msg = _(
                "Attendance Request for <b>{0}</b> to <b>{1}</b> cannot be submitted. "
                "Dates on or before <b>{2}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(from_str, to_str, threshold_str)
        frappe.throw(msg, title=_("Payroll Period Locked"))


def check_compensatory_leave_request_lock(doc, method=None):
    if _has_hr_manager_role():
        return
    if getattr(doc, "custom_status", None) in ("Rejected", "Cancelled"):
        return
    if not (
        doc.docstatus == 0
        and (
            doc.is_new()
            or doc.has_value_changed("employee")
            or doc.has_value_changed("work_from_date")
            or doc.has_value_changed("work_end_date")
        )
    ):
        return
    threshold = _get_lock_threshold()
    if threshold is None:
        return
    from_d = getdate(doc.work_from_date)
    end_d = getdate(doc.work_end_date or doc.work_from_date)
    if end_d <= threshold or from_d <= threshold:
        threshold_str = threshold.strftime("%d-%b-%Y")
        if from_d == end_d:
            date_str = from_d.strftime("%d-%b-%Y")
            msg = _(
                "Compensatory Leave Request for <b>{0}</b> cannot be submitted. "
                "Dates on or before <b>{1}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(date_str, threshold_str)
        else:
            msg = _(
                "Compensatory Leave Request for <b>{0}</b> to <b>{1}</b> cannot be submitted. "
                "Dates on or before <b>{2}</b> are locked. "
                "That payroll period is locked. Please contact HR."
            ).format(from_d.strftime("%d-%b-%Y"), end_d.strftime("%d-%b-%Y"), threshold_str)
        frappe.throw(msg, title=_("Payroll Period Locked"))
