# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from datetime import datetime, timedelta
import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate


def _fmt_hms(val):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%H:%M")
    if isinstance(val, timedelta):
        total = int(val.total_seconds())
        hrs = (total // 3600) % 24
        mins = (total % 3600) // 60
        return f"{hrs:02d}:{mins:02d}"
    s = str(val).strip()
    if not s:
        return None
    parts = s.split(":")
    if len(parts) >= 2:
        return f"{int(parts[0]):02d}:{int(parts[1]):02d}"
    return s


def _fmt_hours(hours_val):
    if hours_val is None:
        return None
    total_mins = int(round(flt(hours_val) * 60))
    if total_mins <= 0:
        return None
    return f"{total_mins // 60}h {total_mins % 60:02d}m"


def _time_diff_hours(from_t, to_t, date_obj, is_night=False):
    if not from_t or not to_t:
        return None
    f_str = str(from_t).strip()
    t_str = str(to_t).strip()
    if len(f_str) == 5:
        f_str += ":00"
    if len(t_str) == 5:
        t_str += ":00"
    try:
        dt1 = get_datetime(f"{date_obj} {f_str}")
        dt2 = get_datetime(f"{date_obj} {t_str}")
        if dt2 <= dt1 and is_night:
            dt2 += timedelta(days=1)
        if dt2 <= dt1:
            return None
        return round((dt2 - dt1).total_seconds() / 3600.0, 2)
    except Exception:
        return None


def _get_cycle_bounds(d_obj):
    if d_obj.day >= 26:
        c_start = d_obj.replace(day=26)
        if d_obj.month == 12:
            c_end = d_obj.replace(year=d_obj.year + 1, month=1, day=25)
        else:
            c_end = d_obj.replace(month=d_obj.month + 1, day=25)
    else:
        c_end = d_obj.replace(day=25)
        if d_obj.month == 1:
            c_start = d_obj.replace(year=d_obj.year - 1, month=12, day=26)
        else:
            c_start = d_obj.replace(month=d_obj.month - 1, day=26)
    return c_start, c_end


def _resolve_shift_info(employee, date_obj, att_shift=None):
    shift_name = att_shift
    if not shift_name:
        sa = frappe.get_all(
            "Shift Assignment",
            filters={
                "employee": employee,
                "docstatus": 1,
                "start_date": ["<=", date_obj],
            },
            fields=["shift_type", "end_date"],
            order_by="start_date desc",
            limit=5,
        )
        for row in sa:
            if not row.end_date or getdate(row.end_date) >= date_obj:
                shift_name = row.shift_type
                break
    if not shift_name:
        shift_name = frappe.db.get_value("Employee", employee, "default_shift")

    if not shift_name:
        return None

    st = frappe.db.get_value(
        "Shift Type",
        shift_name,
        [
            "name",
            "start_time",
            "end_time",
            "begin_check_in_before_shift_start_time",
            "allow_check_out_after_shift_end_time",
            "enable_late_entry_marking",
            "late_entry_grace_period",
            "custom_late_entry_grace_days",
            "custom_late_entry_grace_day_time_limit",
            "working_hours_threshold_for_half_day",
            "working_hours_threshold_for_absent",
        ],
        as_dict=True,
    )
    if not st:
        return None

    start_dt = get_datetime(f"{date_obj} {st.start_time}")
    end_dt = get_datetime(f"{date_obj} {st.end_time}")
    is_night = end_dt <= start_dt
    if is_night:
        end_dt += timedelta(days=1)
    begin_mins = cint(st.begin_check_in_before_shift_start_time)
    after_mins = cint(st.allow_check_out_after_shift_end_time)
    window_start = start_dt - timedelta(minutes=begin_mins)
    window_end = end_dt + timedelta(minutes=after_mins)
    grace_mins = cint(st.late_entry_grace_period) if st.late_entry_grace_period is not None else 16
    lop_mins = cint(st.custom_late_entry_grace_day_time_limit) if st.custom_late_entry_grace_day_time_limit is not None else 31
    grace_cutoff_dt = start_dt + timedelta(minutes=grace_mins)
    lop_cutoff_dt = start_dt + timedelta(minutes=lop_mins)
    return {
        "name": st.name,
        "start_time": _fmt_hms(st.start_time),
        "end_time": _fmt_hms(st.end_time),
        "is_night": is_night,
        "shift_start_dt": start_dt,
        "window_start": window_start,
        "window_end": window_end,
        "enable_late_entry_marking": cint(st.enable_late_entry_marking),
        "grace_cutoff": grace_cutoff_dt.strftime("%H:%M"),
        "lop_cutoff": lop_cutoff_dt.strftime("%H:%M"),
        "grace_cutoff_dt": grace_cutoff_dt,
        "lop_cutoff_dt": lop_cutoff_dt,
        "max_grace_days": cint(st.custom_late_entry_grace_days) if st.custom_late_entry_grace_days is not None else 5,
        "full_day_threshold": flt(st.working_hours_threshold_for_half_day),
        "half_day_threshold": flt(st.working_hours_threshold_for_absent),
    }


def is_authorized_attendance_viewer(employee: str, user: str | None = None) -> bool:
    """Return True if user is Administrator, HR/System Manager, self, leave_approver, or upward reports_to manager."""
    user = user or frappe.session.user
    if not user or user == "Guest" or not employee:
        return False
    if user == "Administrator":
        return True
    roles = set(frappe.get_roles(user))
    if roles & {"HR Manager", "HR User", "System Manager"}:
        return True

    emp_row = frappe.db.get_value("Employee", employee, ["user_id", "leave_approver", "reports_to"], as_dict=True)
    if not emp_row:
        return False
    if emp_row.user_id == user or emp_row.leave_approver == user:
        return True

    visited = {employee}
    cur_mgr = emp_row.reports_to
    while cur_mgr and cur_mgr not in visited:
        visited.add(cur_mgr)
        mgr_row = frappe.db.get_value("Employee", cur_mgr, ["user_id", "reports_to"], as_dict=True)
        if not mgr_row:
            break
        if mgr_row.user_id == user:
            return True
        cur_mgr = mgr_row.reports_to
    return False


@frappe.whitelist()
def get_checkin_log(employee, date):
    """Fetch check-in logs, Stage 2/3 payroll explanation, leaves, and requests for a cell."""
    if not employee or not frappe.db.exists("Employee", employee):
        frappe.throw(_("Invalid or missing Employee"), frappe.ValidationError)

    try:
        date_obj = getdate(date)
    except Exception:
        frappe.throw(_("Invalid date format"), frappe.ValidationError)

    if not frappe.has_permission("Employee Checkin", "read"):
        frappe.throw(_("Not permitted to view Employee Checkin"), frappe.PermissionError)
    if not is_authorized_attendance_viewer(employee):
        frappe.throw(_("Not permitted to view records for this employee"), frappe.PermissionError)

    return _build_checkin_log_data(employee, date_obj)


def _build_checkin_log_data(employee, date_obj):
    date_str = str(date_obj)

    att = frappe.db.get_value(
        "Attendance",
        {"employee": employee, "attendance_date": date_obj, "docstatus": 1},
        [
            "name",
            "status",
            "shift",
            "half_day_status",
            "leave_type",
            "leave_application",
            "working_hours",
            "in_time",
            "out_time",
            "attendance_request",
            "custom_attendance_request",
            "custom_permission_regularized",
            "custom_permission_request",
            "custom_permission_type",
            "custom_permission_hours",
            "custom_absent_due_to_missing_checkout",
            "custom_absent_reason",
            "custom_late_lop_applied",
            "custom_late_grace_used",
        ],
        as_dict=True,
    )

    shift_info = _resolve_shift_info(employee, date_obj, att.shift if att else None)
    is_night = bool(shift_info and shift_info["is_night"])

    # Fetch Employee Checkin logs with shift-wise window isolation
    # Uses Shift Type's start_time, end_time, begin_check_in_before_shift_start_time,
    # and allow_check_out_after_shift_end_time.
    logs_by_name = {}
    if att and att.name:
        for l in frappe.get_all(
            "Employee Checkin",
            filters={"employee": employee, "attendance": att.name},
            fields=["name", "time", "log_type", "shift", "shift_start", "device_id", "custom_auto_closed", "custom_validated_shift_location", "latitude", "longitude"],
            order_by="time asc",
            limit=100,
        ):
            logs_by_name[l.name] = l

    shift_start_logs = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": employee,
            "shift_start": ["between", [f"{date_str} 00:00:00", f"{date_str} 23:59:59"]],
        },
        fields=["name", "time", "log_type", "shift", "shift_start", "device_id", "custom_auto_closed", "custom_validated_shift_location", "latitude", "longitude"],
        order_by="time asc",
        limit=100,
    )
    for l in shift_start_logs:
        logs_by_name.setdefault(l.name, l)

    day_start_dt = get_datetime(f"{date_str} 00:00:00")
    day_end_dt = get_datetime(f"{date_str} 23:59:59")
    if shift_info:
        win_start = shift_info["window_start"]
        win_end = shift_info["window_end"]
        q_start = win_start if is_night else min(win_start, day_start_dt)
        q_end = max(win_end, day_end_dt)
    else:
        win_start = day_start_dt
        win_end = day_end_dt
        q_start = day_start_dt
        q_end = day_end_dt

    window_logs = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": employee,
            "time": ["between", [q_start, q_end]],
        },
        fields=["name", "time", "log_type", "shift", "shift_start", "device_id", "custom_auto_closed", "custom_validated_shift_location", "latitude", "longitude"],
        order_by="time asc",
        limit=100,
    )
    for l in window_logs:
        if l.name in logs_by_name:
            continue
        # Exclude logs whose shift_start explicitly belongs to another shift date (e.g. previous night's 06:00 OUT)
        if l.shift_start and getdate(l.shift_start) != date_obj:
            continue
        # If shift_start is NULL on an overnight shift, exclude early-morning OUTs (< 12:00 on date_obj) belonging to previous shift
        if is_night and not l.shift_start and l.log_type == "OUT" and l.time and getdate(l.time) == date_obj and l.time.hour < 12:
            continue
        # For punches spilling into next calendar day (via allow_check_out_after_shift_end_time or night shift),
        # only include OUT punches within win_end matching this shift.
        if l.time and getdate(l.time) > date_obj:
            if l.log_type != "OUT" or l.time > win_end:
                continue
            if l.shift and shift_info and l.shift != shift_info["name"]:
                continue
        logs_by_name[l.name] = l

    all_logs = sorted(logs_by_name.values(), key=lambda x: x.time)[:100]
    ins = [l for l in all_logs if l.log_type == "IN"]
    outs = [l for l in all_logs if l.log_type == "OUT"]
    first_in = ins[0] if ins else None
    real_outs = [
        o for o in outs
        if not cint(o.custom_auto_closed) and (not first_in or (o.time - first_in.time).total_seconds() >= 60)
    ]
    last_out = real_outs[-1] if real_outs else (outs[-1] if outs else None)

    punch_duration_hrs = None
    total_duration = None
    if first_in and last_out and not cint(last_out.custom_auto_closed) and (last_out.time - first_in.time).total_seconds() >= 60:
        punch_duration_hrs = (last_out.time - first_in.time).total_seconds() / 3600.0
        total_duration = _fmt_hours(punch_duration_hrs)

    formatted_logs = []
    for l in all_logs:
        note = "Auto-closed by system (no real check-out)" if (cint(l.custom_auto_closed) and l.log_type == "OUT") else ""
        lat = flt(l.latitude) if l.latitude else 0.0
        lon = flt(l.longitude) if l.longitude else 0.0
        formatted_logs.append({
            "name": l.name,
            "time": l.time.strftime("%H:%M:%S") if l.time else "",
            "date": l.time.strftime("%d-%m-%Y") if l.time else "",
            "log_type": l.log_type,
            "shift": l.shift or "",
            "device_id": l.device_id or "",
            "location": l.custom_validated_shift_location or "",
            "lat_long": f"{lat:.4f}, {lon:.4f}" if (lat or lon) else "",
            "auto_closed": cint(l.custom_auto_closed),
            "note": note,
        })

    # Cycle Grace details
    c_start, c_end = _get_cycle_bounds(date_obj)
    grace_rows = frappe.get_all(
        "Attendance",
        filters={
            "employee": employee,
            "docstatus": 1,
            "custom_late_grace_used": 1,
            "attendance_date": ["between", [c_start, c_end]],
        },
        fields=["attendance_date"],
        order_by="attendance_date asc",
    )
    grace_dates = [str(g.attendance_date) for g in grace_rows]
    max_grace = shift_info["max_grace_days"] if shift_info else 5

    # Leaves overlapping date_obj
    leaves = []
    leave_rows = frappe.get_all(
        "Leave Application",
        filters={
            "employee": employee,
            "docstatus": ["in", [0, 1]],
            "status": ["in", ["Open", "Applied", "Approved"]],
            "from_date": ["<=", date_obj],
            "to_date": [">=", date_obj],
        },
        fields=["name", "leave_type", "status", "docstatus", "from_date", "to_date", "half_day", "half_day_date", "description"],
    )
    for la in leave_rows:
        is_lwp = bool(cint(frappe.db.get_value("Leave Type", la.leave_type, "is_lwp")))
        is_half = bool(cint(la.half_day) and (not la.half_day_date or getdate(la.half_day_date) == date_obj))
        leaves.append({
            "name": la.name,
            "leave_type": la.leave_type,
            "status": "Approved" if la.docstatus == 1 else "Pending Approval",
            "from_date": str(la.from_date),
            "to_date": str(la.to_date),
            "is_half_day": is_half,
            "coverage_label": "Half Day (0.5)" if is_half else "Full Day (1.0)",
            "is_lwp": is_lwp,
            "reason": la.description or "",
        })

    # Requests (Attendance Request + Permission + Compensatory Leave Request)
    requests_out = []
    ar_rows = frappe.get_all(
        "Attendance Request",
        filters={
            "employee": employee,
            "docstatus": ["in", [0, 1]],
            "from_date": ["<=", date_obj],
            "to_date": [">=", date_obj],
        },
        fields=[
            "name",
            "reason",
            "from_date",
            "to_date",
            "half_day",
            "half_day_date",
            "docstatus",
            "workflow_state",
            "explanation",
            "custom_from_time",
            "custom_to_time",
            "custom_permission_from_time",
            "custom_permission_to_time",
            "custom_permission_hours",
        ],
    )
    from hrms_custom.overrides.attendance_request import _get_permission_reason_names

    perm_reasons_low = {r.strip().lower() for r in _get_permission_reason_names()} or {"late in", "early out"}
    seen_ar = set()
    for ar in ar_rows:
        wf_state = (ar.workflow_state or "").strip()
        if ar.docstatus == 0 and wf_state in ("Rejected", "Cancelled"):
            continue
        seen_ar.add(ar.name)
        reason_low = (ar.reason or "").strip().lower()
        is_perm = reason_low in perm_reasons_low
        f_time = _fmt_hms(ar.custom_permission_from_time if is_perm else ar.custom_from_time)
        t_time = _fmt_hms(ar.custom_permission_to_time if is_perm else ar.custom_to_time)
        req_hrs = flt(ar.custom_permission_hours) if is_perm else _time_diff_hours(f_time, t_time, date_obj, is_night)
        dur_label = _fmt_hours(req_hrs)

        if is_perm:
            cov_label = f"Permission ({dur_label})" if dur_label else "Permission (Covers Full Day)"
        elif reason_low == "work from home":
            is_half = bool(cint(ar.half_day) and (not ar.half_day_date or getdate(ar.half_day_date) == date_obj))
            cov_label = "Covers Half Day (0.5)" if is_half else "Covers Full Day (1.0)"
        else:
            is_half = bool(cint(ar.half_day) and (not ar.half_day_date or getdate(ar.half_day_date) == date_obj))
            if ar.docstatus == 1 and att and att.status == "Half Day":
                is_half = True
            elif ar.docstatus == 0 and shift_info and req_hrs is not None:
                merged_hrs = flt(req_hrs) + (flt(punch_duration_hrs) if reason_low == "on duty" and punch_duration_hrs else 0.0)
                fd_thresh = shift_info["full_day_threshold"]
                if fd_thresh > 0 and merged_hrs < fd_thresh:
                    is_half = True
            prefix = "Covers" if ar.docstatus == 1 else "Will cover"
            cov_label = f"{prefix} Half Day (0.5)" if is_half else f"{prefix} Full Day (1.0)"

        requests_out.append({
            "doctype": "Attendance Request",
            "name": ar.name,
            "reason": ar.reason,
            "status": "Approved" if ar.docstatus == 1 else (wf_state or "Pending Approval"),
            "from_date": str(ar.from_date),
            "to_date": str(ar.to_date),
            "from_time": f_time,
            "to_time": t_time,
            "duration_label": dur_label,
            "coverage_label": cov_label,
            "explanation": ar.explanation or "",
        })

    # Ensure linked permission/attendance request is included even if dates differed
    for linked_name in (
        (att.custom_attendance_request if att else None),
        (att.attendance_request if att else None),
        (att.custom_permission_request if att else None),
    ):
        if linked_name and linked_name not in seen_ar:
            ar = frappe.db.get_value(
                "Attendance Request",
                linked_name,
                [
                    "name", "reason", "from_date", "to_date", "half_day", "docstatus", "workflow_state",
                    "explanation", "custom_from_time", "custom_to_time",
                    "custom_permission_from_time", "custom_permission_to_time", "custom_permission_hours",
                ],
                as_dict=True,
            )
            if ar:
                seen_ar.add(ar.name)
                reason_low = (ar.reason or "").strip().lower()
                is_perm = reason_low in ("late in", "early out")
                f_time = _fmt_hms(ar.custom_permission_from_time if is_perm else ar.custom_from_time)
                t_time = _fmt_hms(ar.custom_permission_to_time if is_perm else ar.custom_to_time)
                req_hrs = flt(ar.custom_permission_hours) if is_perm else _time_diff_hours(f_time, t_time, date_obj, is_night)
                dur_label = _fmt_hours(req_hrs)
                requests_out.append({
                    "doctype": "Attendance Request",
                    "name": ar.name,
                    "reason": ar.reason,
                    "status": "Approved" if ar.docstatus == 1 else (ar.workflow_state or "Pending Approval"),
                    "from_date": str(ar.from_date),
                    "to_date": str(ar.to_date),
                    "from_time": f_time,
                    "to_time": t_time,
                    "duration_label": dur_label,
                    "coverage_label": f"Permission ({dur_label})" if is_perm and dur_label else ("Covers Half Day (0.5)" if cint(ar.half_day) else "Covers Full Day (1.0)"),
                    "explanation": ar.explanation or "",
                })

    # Compensatory Leave Requests overlapping date_obj
    clr_meta = frappe.get_meta("Compensatory Leave Request")
    clr_fields = ["name", "leave_type", "work_from_date", "work_end_date", "half_day", "half_day_date", "reason", "docstatus"]
    if clr_meta.has_field("custom_status"):
        clr_fields.append("custom_status")
    for clr in frappe.get_all(
        "Compensatory Leave Request",
        filters={
            "employee": employee,
            "docstatus": ["in", [0, 1]],
            "work_from_date": ["<=", date_obj],
            "work_end_date": [">=", date_obj],
        },
        fields=clr_fields,
    ):
        c_status = clr.get("custom_status") or ("Approved" if clr.docstatus == 1 else "Pending Approval")
        if clr.docstatus == 0 and c_status in ("Rejected", "Cancelled"):
            continue
        is_half = bool(cint(clr.half_day) and (not clr.half_day_date or getdate(clr.half_day_date) == date_obj))
        requests_out.append({
            "doctype": "Compensatory Leave Request",
            "name": clr.name,
            "reason": f"Comp-Off Credit ({clr.leave_type})",
            "status": c_status,
            "from_date": str(clr.work_from_date),
            "to_date": str(clr.work_end_date),
            "from_time": None,
            "to_time": None,
            "duration_label": "0.5d" if is_half else "1.0d",
            "coverage_label": "Half Day Credit (0.5)" if is_half else "Full Day Credit (1.0)",
            "explanation": clr.reason or "",
        })

    # Build plain-English "Why This Status?" narrative & Payroll Impact
    in_str = first_in.time.strftime("%H:%M") if first_in else (_fmt_hms(att.in_time) if att and att.in_time else None)
    out_str = last_out.time.strftime("%H:%M") if last_out else (_fmt_hms(att.out_time) if att and att.out_time else None)
    last_out_auto = bool(last_out and cint(last_out.custom_auto_closed))
    eff_hours_str = _fmt_hours(att.working_hours) if (att and flt(att.working_hours) > 0) else total_duration

    explanation_summary, payroll_impact = _build_day_explanation(
        att=att,
        in_str=in_str,
        out_str=out_str,
        last_out_auto=last_out_auto,
        punch_dur_str=total_duration,
        eff_dur_str=eff_hours_str,
        shift_info=shift_info,
        leaves=leaves,
        requests_out=requests_out,
        grace_dates=grace_dates,
        max_grace=max_grace,
    )

    return {
        "attendance_status": att.status if att else "No Attendance record",
        "attendance_name": att.name if att else None,
        "attendance_request": (att.custom_attendance_request or att.attendance_request) if att else None,
        "first_in": in_str,
        "first_in_dt": get_datetime(first_in.time) if first_in else (get_datetime(att.in_time) if (att and att.in_time) else None),
        "last_out": out_str,
        "last_out_auto_closed": last_out_auto,
        "total_duration": total_duration,
        "effective_duration": eff_hours_str,
        "shift_info": shift_info,
        "grace_info": {
            "used_count": len(grace_dates),
            "max_grace_days": max_grace,
            "grace_dates": grace_dates,
        },
        "payroll_impact": payroll_impact,
        "explanation_summary": explanation_summary,
        "leaves": leaves,
        "requests": requests_out,
        "logs": formatted_logs,
    }


def _build_day_explanation(
    att,
    in_str,
    out_str,
    last_out_auto,
    punch_dur_str,
    eff_dur_str,
    shift_info,
    leaves,
    requests_out,
    grace_dates,
    max_grace,
):
    parts = []
    if in_str and out_str and not last_out_auto:
        parts.append(f"Checked in {in_str} – {out_str}" + (f" ({punch_dur_str} real punches)" if punch_dur_str else "") + ".")
    elif in_str and last_out_auto:
        parts.append(f"Checked in at {in_str} with no real check-out (auto-closed at {out_str}).")
    elif in_str:
        parts.append(f"Checked in at {in_str} with missing check-out.")

    approved_reqs = [r for r in requests_out if r["status"] == "Approved"]
    pending_reqs = [r for r in requests_out if r["status"] != "Approved"]
    approved_leaves = [l for l in leaves if l["status"] == "Approved"]
    pending_leaves = [l for l in leaves if l["status"] != "Approved"]

    for r in approved_reqs:
        t_win = f" ({r['from_time']} – {r['to_time']})" if (r.get("from_time") and r.get("to_time")) else ""
        parts.append(f"Approved {r['reason']}{t_win} [{r['coverage_label']}].")
    for l in approved_leaves:
        lwp_tag = "Unpaid LWP" if l["is_lwp"] else "Paid Leave"
        parts.append(f"Approved {l['leave_type']} ({lwp_tag}, {l['coverage_label']}).")

    if not att:
        if pending_reqs or pending_leaves:
            parts.append("No submitted Attendance record yet; pending request is awaiting approval.")
        else:
            parts.append("No submitted Attendance record for this date.")
        return " ".join(parts), {"label": "Unmarked / Holiday", "tone": "slate"}

    is_missing_co = bool(cint(att.custom_absent_due_to_missing_checkout) == 1)
    if att.status == "On Leave":
        is_lwp = any(l["is_lwp"] for l in approved_leaves) or ("loss of pay" in (att.leave_type or "").lower() or "without pay" in (att.leave_type or "").lower())
        if is_lwp:
            return " ".join(parts), {"label": "0.0 Payable · 1.0 LOP", "tone": "red"}
        return " ".join(parts), {"label": "1.0 Payable (Paid Leave)", "tone": "blue"}

    if att.status == "Half Day":
        has_half_ar = any(r.get("reason") in ("Regularization", "On Duty") for r in approved_reqs)
        if is_missing_co:
            parts.append("Missing final check-out triggered 0.5 Half-Day LOP.")
            impact = {"label": "0.5 Payable · 0.5 LOP", "tone": "red"}
        elif cint(att.custom_late_lop_applied) == 1:
            if shift_info and in_str and in_str >= shift_info["lop_cutoff"]:
                parts.append(f"Arrival {in_str} reached Late LOP cutoff (>= {shift_info['lop_cutoff']}) -> 0.5 Half-Day LOP.")
            else:
                parts.append(f"Late arrival consumed all {max_grace}/{max_grace} cycle grace days -> 0.5 Half-Day LOP.")
            impact = {"label": "0.5 Payable · 0.5 LOP", "tone": "red"}
        elif has_half_ar and not att.leave_application:
            parts.append("Request covers Half Day only; remaining half is unpaid/absent.")
            impact = {"label": "0.5 Payable · 0.5 Absent/LOP", "tone": "amber"}
        elif att.leave_type:
            is_lwp = bool(cint(frappe.db.get_value("Leave Type", att.leave_type, "is_lwp"))) or (
                "loss of pay" in att.leave_type.lower() or "without pay" in att.leave_type.lower()
            )
            if is_lwp:
                if shift_info and shift_info["full_day_threshold"] > 0:
                    parts.append(f"Effective hours ({eff_dur_str or '0h'}) below full-day threshold ({shift_info['full_day_threshold']}h) -> 0.5 Half-Day LOP.")
                impact = {"label": "0.5 Payable · 0.5 LOP", "tone": "red"}
            elif att.half_day_status == "Absent" and not has_half_ar:
                parts.append(f"Half-day {att.leave_type} approved, other half marked Absent.")
                impact = {"label": "0.5 Paid Leave · 0.5 Absent", "tone": "amber"}
            else:
                parts.append(f"Half-day {att.leave_type} + worked other half -> 0 LOP.")
                impact = {"label": "1.0 Payable (0.5 Work + 0.5 Leave)", "tone": "blue"}
        elif approved_reqs:
            parts.append("Request covers Half Day only; remaining half is unpaid/absent.")
            impact = {"label": "0.5 Payable · 0.5 Absent/LOP", "tone": "amber"}
        else:
            impact = {"label": "0.5 Payable · 0.5 Absent/LOP", "tone": "amber"}

        for r in pending_reqs:
            t_win = f" ({r['from_time']} – {r['to_time']})" if (r.get("from_time") and r.get("to_time")) else ""
            parts.append(f"Pending {r['reason']}{t_win} [{r['coverage_label']}].")
        return " ".join(parts), impact

    if att.status == "Absent":
        if is_missing_co:
            parts.append(att.custom_absent_reason or "Missing final check-out.")
        else:
            parts.append(att.custom_absent_reason or "Marked Absent (insufficient hours or no punches).")
        return " ".join(parts), {"label": "0.0 Payable · 1.0 Absent", "tone": "red"}

    # Present / Work From Home
    if cint(att.custom_late_grace_used) == 1:
        parts.append(f"Used 1 Late Grace day ({len(grace_dates)}/{max_grace} used in payroll cycle) -> 0 LOP.")
    elif eff_dur_str and shift_info and shift_info["full_day_threshold"] > 0:
        parts.append(f"Effective hours {eff_dur_str} meet {shift_info['full_day_threshold']}h threshold -> Full-Day {att.status}.")
    else:
        parts.append(f"Marked Full-Day {att.status}.")

    for r in pending_reqs:
        t_win = f" ({r['from_time']} – {r['to_time']})" if (r.get("from_time") and r.get("to_time")) else ""
        parts.append(f"Pending {r['reason']}{t_win} [{r['coverage_label']}].")
    for l in pending_leaves:
        parts.append(f"Pending {l['leave_type']} ({l['coverage_label']}).")

    return " ".join(parts), {"label": "1.0 Payable · 0.0 LOP", "tone": "green"}
