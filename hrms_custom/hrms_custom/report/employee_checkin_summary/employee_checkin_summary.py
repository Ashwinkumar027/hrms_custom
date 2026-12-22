import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, flt, format_date, get_datetime, getdate, today
from hrms_custom.hrms_custom.report.consolidated_attendance_sheet.consolidated_attendance_sheet import (
    _get_downward_chain,
    _get_holiday_maps,
)


def execute(filters=None):
    filters = frappe._dict(filters or {})
    if filters.get("status") == "Not Checked In":
        return execute_not_checked_in(filters)

    columns = get_columns()
    data = get_data(filters)
    message = _get_kpi_summary_html(data)
    return columns, data, message, None


def get_columns():
    return [
        {"label": _("Employee"), "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 140},
        {"label": _("Employee Name"), "fieldname": "employee_name", "fieldtype": "Data", "width": 160},
        {"label": _("Date"), "fieldname": "log_date", "fieldtype": "Date", "width": 115, "align": "center"},
        {"label": _("Check In"), "fieldname": "check_in", "fieldtype": "Data", "width": 95, "align": "center"},
        {"label": _("Check Out"), "fieldname": "check_out", "fieldtype": "Data", "width": 95, "align": "center"},
        {"label": _("Working Hours"), "fieldname": "working_hours", "fieldtype": "Data", "width": 110, "align": "center"},
        {"label": _("Arrival Status"), "fieldname": "arrival_status", "fieldtype": "Data", "width": 130, "align": "center"},
        {"label": _("Checkout Type"), "fieldname": "auto_closed", "fieldtype": "Data", "width": 130, "align": "center"},
        {"label": _("Check-in GPS"), "fieldname": "check_in_lat_long", "fieldtype": "Data", "width": 145},
        {"label": _("Check-out GPS"), "fieldname": "check_out_lat_long", "fieldtype": "Data", "width": 145},
        {"label": _("Shift"), "fieldname": "shift", "fieldtype": "Link", "options": "Shift Type", "width": 130},
        {"label": _("Check-in Location"), "fieldname": "location", "fieldtype": "Data", "width": 145},
        {"label": _("Check-out Location"), "fieldname": "check_out_location", "fieldtype": "Data", "width": 145},
        {"label": _("Company"), "fieldname": "company", "fieldtype": "Link", "options": "Company", "width": 160},
        {"label": _("Department"), "fieldname": "department", "fieldtype": "Link", "options": "Department", "width": 140},
        {"label": _("Branch"), "fieldname": "branch", "fieldtype": "Link", "options": "Branch", "width": 120},
    ]


def get_employees(filters, start_date=None, end_date=None):
    emp_filters = {}
    if filters.get("employee"):
        emp_filters["name"] = filters.employee
    if filters.get("company"):
        emp_filters["company"] = filters.company
    if filters.get("department") and filters.department != "All Departments":
        emp_filters["department"] = filters.department
    if filters.get("branch"):
        emp_filters["branch"] = filters.branch

    employees = frappe.get_list(
        "Employee",
        filters=emp_filters,
        fields=[
            "name",
            "employee_name",
            "status",
            "company",
            "department",
            "branch",
            "holiday_list",
            "date_of_joining",
            "relieving_date",
        ],
    )

    if filters.get("reports_to"):
        allowed = _get_downward_chain(filters.reports_to, include_left_since=start_date)
        employees = [e for e in employees if e.name in allowed]

    filtered = {}
    for e in employees:
        doj = getdate(e.date_of_joining) if e.date_of_joining else None
        rel = getdate(e.relieving_date) if e.relieving_date else None
        if filters.get("employee"):
            filtered[e.name] = e
        elif e.status == "Active" and (not end_date or not doj or doj <= end_date):
            filtered[e.name] = e
        elif e.status == "Left" and start_date and rel and rel >= start_date and (not doj or doj <= end_date):
            filtered[e.name] = e
    return filtered


def _format_lat_long(log):
    if not log:
        return ""
    lat = getattr(log, "latitude", None)
    lon = getattr(log, "longitude", None)
    if isinstance(lat, str):
        lat = lat.strip() or None
    if isinstance(lon, str):
        lon = lon.strip() or None

    lat_val = flt(lat) if lat is not None else None
    lon_val = flt(lon) if lon is not None else None
    has_lat = bool(lat_val)
    has_lon = bool(lon_val)

    if has_lat and has_lon:
        return f"{lat}, {lon}"
    elif has_lat:
        return str(lat)
    elif has_lon:
        return str(lon)
    return ""


def _resolve_shift_cutoffs(shift_names):
    if not shift_names:
        return {}
    rows = frappe.get_all(
        "Shift Type",
        filters={"name": ["in", list(shift_names)]},
        fields=[
            "name",
            "start_time",
            "end_time",
            "enable_late_entry_marking",
            "late_entry_grace_period",
            "custom_late_entry_grace_day_time_limit",
        ],
    )
    out = {}
    for st in rows:
        out[st.name] = {
            "start_time": st.start_time,
            "end_time": st.end_time,
            "is_night": bool(st.end_time <= st.start_time),
            "enable_late": cint(st.enable_late_entry_marking),
            "grace_mins": cint(st.late_entry_grace_period) if st.late_entry_grace_period is not None else 16,
            "lop_mins": cint(st.custom_late_entry_grace_day_time_limit) if st.custom_late_entry_grace_day_time_limit is not None else 31,
        }
    return out


def get_data(filters):
    if not filters.get("start_date") or not filters.get("end_date"):
        frappe.throw(_("Start Date and End Date are required."))
    start_date = getdate(filters.get("start_date"))
    end_date = getdate(filters.get("end_date"))
    if start_date > end_date:
        frappe.throw(_("Start Date cannot be greater than End Date."))
    if (end_date - start_date).days + 1 > 90:
        frappe.throw(_("Please set a date range of 90 days or less."))

    employee_map = get_employees(filters, start_date=start_date, end_date=end_date)
    if not employee_map:
        return []

    emp_ids = list(employee_map.keys())

    # Include 1 day before start_date to handle overnight shifts cleanly, and 1 day after end_date for morning OUT
    logs = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": ["in", emp_ids],
            "time": ["between", [f"{add_days(start_date, -1)} 00:00:00", f"{add_days(end_date, 1)} 23:59:59"]],
        },
        fields=[
            "name",
            "employee",
            "log_type",
            "time",
            "shift",
            "shift_start",
            "latitude",
            "longitude",
            "custom_auto_closed",
            "custom_validated_shift_location",
        ],
        order_by="employee asc, time asc",
    )

    shift_names = {l.shift for l in logs if l.shift}
    # Preload Shift Assignments and Employee default_shift for logs missing Employee Checkin.shift
    sa_rows = frappe.get_all(
        "Shift Assignment",
        filters={
            "employee": ["in", emp_ids],
            "docstatus": 1,
            "start_date": ["<=", end_date],
        },
        fields=["employee", "shift_type", "start_date", "end_date"],
        order_by="start_date desc",
    )
    sa_by_emp = {}
    for sa in sa_rows:
        if sa.shift_type:
            shift_names.add(sa.shift_type)
            sa_by_emp.setdefault(sa.employee, []).append(sa)

    emp_default_shifts = {
        r.name: r.default_shift
        for r in frappe.get_all(
            "Employee",
            filters={"name": ["in", emp_ids]},
            fields=["name", "default_shift"],
        )
        if r.default_shift
    }
    for dsh in emp_default_shifts.values():
        shift_names.add(dsh)

    shift_meta = _resolve_shift_cutoffs(shift_names)

    grouped = {}
    for log in logs:
        shift_date = getdate(log.shift_start) if log.shift_start else getdate(log.time)
        # Night-shift fallback when shift_start is NULL: early-morning OUT (< 12:00) on overnight shift with no IN on shift_date
        if not log.shift_start and log.log_type == "OUT" and log.time.hour < 12:
            prev_day = add_days(shift_date, -1)
            eff_shift = log.shift or ""
            if not eff_shift:
                for sa in sa_by_emp.get(log.employee, []):
                    if getdate(sa.start_date) <= prev_day and (not sa.end_date or getdate(sa.end_date) >= prev_day):
                        eff_shift = sa.shift_type
                        break
            if not eff_shift:
                eff_shift = emp_default_shifts.get(log.employee, "")
            st = shift_meta.get(eff_shift)
            if st and st["is_night"]:
                prev_logs = grouped.get((log.employee, prev_day), [])
                if any(l.log_type == "IN" for l in prev_logs):
                    shift_date = prev_day
        grouped.setdefault((log.employee, shift_date), []).append(log)

    # Fetch submitted Attendance, active Attendance Requests, and Leave Applications in range
    att_rows = frappe.get_all(
        "Attendance",
        filters={
            "employee": ["in", emp_ids],
            "attendance_date": ["between", [start_date, end_date]],
            "docstatus": 1,
        },
        fields=[
            "employee",
            "attendance_date",
            "status",
            "leave_type",
            "half_day_status",
            "custom_late_grace_used",
            "custom_late_lop_applied",
            "custom_absent_due_to_missing_checkout",
            "custom_permission_regularized",
            "custom_permission_type",
            "custom_attendance_request",
            "attendance_request",
        ],
    )
    att_map = {(a.employee, getdate(a.attendance_date)): a for a in att_rows}

    ar_rows = frappe.get_all(
        "Attendance Request",
        filters={
            "employee": ["in", emp_ids],
            "docstatus": ["in", [0, 1]],
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date],
        },
        fields=["name", "employee", "reason", "from_date", "to_date", "docstatus", "workflow_state"],
    )
    approved_ar_map = {}
    pending_ar_map = {}
    for ar in ar_rows:
        wf = (ar.workflow_state or "").strip()
        if ar.docstatus == 0 and wf in ("Rejected", "Cancelled"):
            continue
        curr = max(getdate(ar.from_date), start_date)
        last = min(getdate(ar.to_date), end_date)
        while curr <= last:
            if ar.docstatus == 1:
                approved_ar_map[(ar.employee, curr)] = ar.reason
            else:
                pending_ar_map[(ar.employee, curr)] = ar.reason
            curr = add_days(curr, 1)

    la_rows = frappe.get_all(
        "Leave Application",
        filters={
            "employee": ["in", emp_ids],
            "docstatus": 1,
            "status": "Approved",
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date],
        },
        fields=["employee", "leave_type", "from_date", "to_date", "half_day", "half_day_date"],
    )
    approved_full_leave = set()
    for la in la_rows:
        curr = max(getdate(la.from_date), start_date)
        last = min(getdate(la.to_date), end_date)
        while curr <= last:
            is_half = bool(cint(la.half_day) and (not la.half_day_date or getdate(la.half_day_date) == curr))
            if not is_half:
                approved_full_leave.add((la.employee, curr))
            curr = add_days(curr, 1)

    data = []
    status_filter = filters.get("status")

    for (employee, log_date), day_logs in sorted(grouped.items(), key=lambda x: (x[0][1], x[0][0])):
        if log_date < start_date or log_date > end_date:
            continue
        emp = employee_map.get(employee)
        if not emp:
            continue

        ins = [l for l in day_logs if l.log_type == "IN"]
        outs = [l for l in day_logs if l.log_type == "OUT"]
        first_in = ins[0] if ins else None

        open_in = None
        paired_secs = 0
        last_real_out = None
        last_auto_out = None
        for dl in day_logs:
            if dl.log_type == "IN":
                if open_in is None:
                    open_in = dl
            elif dl.log_type == "OUT":
                if cint(dl.custom_auto_closed):
                    if open_in is not None or last_real_out is None:
                        last_auto_out = dl
                    open_in = None
                elif open_in is not None:
                    seg_secs = (dl.time - open_in.time).total_seconds()
                    if seg_secs >= 60:
                        paired_secs += int(seg_secs)
                        last_real_out = dl
                        open_in = None
                elif not last_real_out and first_in and (dl.time - first_in.time).total_seconds() >= 60:
                    last_real_out = dl

        auto_closed = ""
        last_out = None
        if not first_in:
            last_out = outs[-1] if outs else None
            row_status = "Missing Check-in"
        elif open_in is not None:
            last_out = last_real_out or (outs[-1] if outs else None)
            row_status = "Missing Check-out"
        elif last_auto_out and (not last_real_out or last_auto_out.time >= last_real_out.time):
            last_out = last_auto_out
            auto_closed = "AUTO"
            row_status = "Auto Closed"
        elif last_real_out:
            last_out = last_real_out
            row_status = "Completed"
        else:
            last_out = outs[-1] if outs else None
            row_status = "Missing Check-out"

        is_regularized = (
            (employee, log_date) in approved_full_leave
            or approved_ar_map.get((employee, log_date), "").strip().lower() in ("regularization", "on duty", "work from home")
        )
        if status_filter == "Unregularized Anomalies":
            if row_status not in ("Missing Check-out", "Missing Check-in", "Auto Closed") or is_regularized:
                continue
        elif status_filter and row_status != status_filter:
            continue

        working_hours = "-"
        if paired_secs >= 60:
            working_hours = f"{paired_secs // 3600}h {(paired_secs % 3600) // 60:02d}m"

        shift = (first_in.shift if first_in and first_in.shift else (last_out.shift if last_out else "")) or ""
        if not shift:
            for sa in sa_by_emp.get(employee, []):
                if getdate(sa.start_date) <= log_date and (not sa.end_date or getdate(sa.end_date) >= log_date):
                    shift = sa.shift_type
                    break
        if not shift:
            shift = emp_default_shifts.get(employee, "")
        att = att_map.get((employee, log_date))
        arrival_status = _compute_arrival_status(first_in, log_date, shift, shift_meta, att, approved_ar_map.get((employee, log_date)))

        data.append({
            "employee": employee,
            "employee_name": emp.employee_name,
            "log_date": log_date,
            "check_in": first_in.time.strftime("%H:%M") if first_in else "",
            "check_out": last_out.time.strftime("%H:%M") if last_out else "",
            "working_hours": working_hours,
            "arrival_status": arrival_status,
            "auto_closed": auto_closed,
            "status": row_status,
            "check_in_lat_long": _format_lat_long(first_in),
            "check_out_lat_long": _format_lat_long(last_out),
            "shift": shift,
            "location": (first_in.custom_validated_shift_location if first_in else "") or "",
            "check_out_location": (last_out.custom_validated_shift_location if last_out and not cint(last_out.custom_auto_closed) else "") or "",
            "company": emp.company,
            "department": emp.department,
            "branch": emp.branch,
        })

    return data


def _compute_arrival_status(first_in, log_date, shift, shift_meta, att, approved_reason):
    reason_low = (approved_reason or "").strip().lower()
    is_att_penalized_half_day = bool(
        att
        and att.status == "Half Day"
        and (cint(att.custom_late_lop_applied) == 1 or cint(att.custom_absent_due_to_missing_checkout) == 1)
    )
    if reason_low in ("regularization", "on duty"):
        if not (att and att.status == "Absent") and not is_att_penalized_half_day:
            return "Regularized"
    elif reason_low == "work from home":
        if not (
            att
            and (
                att.status == "Absent"
                or is_att_penalized_half_day
                or cint(att.custom_late_lop_applied) == 1
                or cint(att.custom_late_grace_used) == 1
            )
        ):
            return "Regularized"
    if att and att.status != "Absent" and cint(att.custom_permission_regularized) == 1 and (att.custom_permission_type or "").lower() == "late in" and first_in:
        return "Regularized"
    if reason_low == "late in" and first_in and (not att or (att.status != "Absent" and not is_att_penalized_half_day)):
        return "Regularized"

    if not first_in:
        return "Missing In"

    if att:
        if cint(att.custom_late_lop_applied) == 1:
            return "Late LOP"
        if cint(att.custom_late_grace_used) == 1:
            return "Grace Used"
        if att.status in ("Present", "Work From Home"):
            return "On Time"

    st = shift_meta.get(shift)
    if not st or not st["enable_late"]:
        return "On Time"

    start_dt = get_datetime(f"{log_date} {st['start_time']}")
    if st["is_night"] and first_in.time < start_dt and first_in.time.hour < 12 and start_dt.hour >= 12:
        start_dt = add_days(start_dt, -1)
    grace_cutoff = start_dt + frappe.utils.datetime.timedelta(minutes=st["grace_mins"])
    lop_cutoff = start_dt + frappe.utils.datetime.timedelta(minutes=st["lop_mins"])

    if first_in.time >= lop_cutoff:
        return "Late LOP"
    if first_in.time >= grace_cutoff:
        return "Grace Used"
    return "On Time"


def _get_kpi_summary_html(data):
    """Generate 4 executive KPI cards for Checkin Summary."""
    total_logs = len(data)
    missing_count = 0
    auto_closed_count = 0
    total_duration_secs = 0
    valid_duration_count = 0

    for r in data:
        status = r.get("status")
        if status in ("Missing Check-out", "Missing Check-in"):
            missing_count += 1
        elif status == "Auto Closed":
            auto_closed_count += 1

        wh = r.get("working_hours", "-")
        if wh and wh != "-" and "h" in wh and status == "Completed":
            try:
                parts = wh.split("h")
                hrs = int(parts[0].strip())
                mins = int(parts[1].replace("m", "").strip())
                secs = hrs * 3600 + mins * 60
                if secs >= 60:
                    total_duration_secs += secs
                    valid_duration_count += 1
            except Exception:
                pass

    avg_wh = "0.0h"
    if valid_duration_count > 0:
        avg_hrs = (total_duration_secs / valid_duration_count) / 3600.0
        avg_wh = f"{avg_hrs:.1f}h"

    return f"""
    <div style="display: flex; gap: 14px; margin-bottom: 14px; flex-wrap: wrap; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">
        <div style="flex: 1; min-width: 170px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); border-left: 4px solid #3b82f6;">
            <div style="font-size: 11px; font-weight: 600; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;">Total Logged Shifts</div>
            <div style="font-size: 22px; font-weight: 700; color: #1e293b; margin-top: 2px;">{total_logs} <span style="font-size: 12px; font-weight: 500; color: #94a3b8;">Logs</span></div>
        </div>
        <div style="flex: 1; min-width: 170px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); border-left: 4px solid #e74c3c;">
            <div style="font-size: 11px; font-weight: 600; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;">Missing In / Out</div>
            <div style="font-size: 22px; font-weight: 700; color: #e74c3c; margin-top: 2px;">{missing_count} <span style="font-size: 12px; font-weight: 500; color: #94a3b8;">Anomalies</span></div>
        </div>
        <div style="flex: 1; min-width: 170px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); border-left: 4px solid #ea580c;">
            <div style="font-size: 11px; font-weight: 600; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;">Auto Closed</div>
            <div style="font-size: 22px; font-weight: 700; color: #ea580c; margin-top: 2px;">{auto_closed_count} <span style="font-size: 12px; font-weight: 500; color: #94a3b8;">Shifts</span></div>
        </div>
        <div style="flex: 1; min-width: 170px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); border-left: 4px solid #10b981;">
            <div style="font-size: 11px; font-weight: 600; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;">Avg. Working Hours</div>
            <div style="font-size: 22px; font-weight: 700; color: #0f766e; margin-top: 2px;">{avg_wh} <span style="font-size: 12px; font-weight: 500; color: #94a3b8;">/ Day</span></div>
        </div>
    </div>
    """


def get_not_checked_in_columns():
    return [
        {"label": _("Employee"), "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 140},
        {"label": _("Employee Name"), "fieldname": "employee_name", "fieldtype": "Data", "width": 160},
        {"label": _("Date"), "fieldname": "log_date", "fieldtype": "Date", "width": 115, "align": "center"},
        {"label": _("Day Status"), "fieldname": "day_status", "fieldtype": "Data", "width": 140, "align": "center"},
        {"label": _("Company"), "fieldname": "company", "fieldtype": "Link", "options": "Company", "width": 160},
        {"label": _("Department"), "fieldname": "department", "fieldtype": "Link", "options": "Department", "width": 140},
        {"label": _("Branch"), "fieldname": "branch", "fieldtype": "Link", "options": "Branch", "width": 120},
    ]


def execute_not_checked_in(filters):
    if not filters.get("start_date") or not filters.get("end_date"):
        frappe.throw(_("Start Date and End Date are required."))
    start_date = getdate(filters.get("start_date"))
    end_date = getdate(filters.get("end_date"))

    if start_date > end_date:
        frappe.throw(_("Start Date cannot be greater than End Date."))
    if (end_date - start_date).days + 1 > 31:
        frappe.throw(_("Date range cannot exceed 31 days."))

    today_date = getdate(today())
    if start_date > today_date:
        frappe.throw(_("Start date is in the future."))

    effective_end_date = min(end_date, today_date)
    includes_today = start_date <= today_date <= end_date
    columns = get_not_checked_in_columns()

    employee_map = get_employees(filters, start_date=start_date, end_date=effective_end_date)
    if not employee_map:
        start_str = format_date(start_date)
        end_str = format_date(effective_end_date)
        msg_text = f"0 missing check-in days across 0 employees from {start_str} to {end_str}."
        if includes_today:
            msg_text += " Includes today - some employees may still check in."
        message = f"""<div style="font-size: 13px; font-weight: 500; color: #334155; padding: 10px 14px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; margin-bottom: 12px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">{msg_text}</div>"""
        return columns, [], message, None

    emp_list = list(employee_map.values())
    emp_names = [e.name for e in emp_list]
    resolve_holiday, _ = _get_holiday_maps(emp_list, start_date, effective_end_date)

    checkins = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": ["in", emp_names],
            "log_type": "IN",
            "time": ["between", [f"{add_days(start_date, -1)} 18:00:00", f"{add_days(effective_end_date, 1)} 12:00:00"]],
        },
        fields=["employee", "time", "shift_start"],
    )
    checked_in_set = {(c.employee, getdate(c.shift_start or c.time)) for c in checkins}

    attendances = frappe.get_all(
        "Attendance",
        filters={
            "employee": ["in", emp_names],
            "attendance_date": ["between", [start_date, effective_end_date]],
            "docstatus": 1,
        },
        fields=["employee", "attendance_date", "status"],
    )
    att_status_map = {(a.employee, getdate(a.attendance_date)): a.status for a in attendances}

    date_list = []
    curr_date = start_date
    while curr_date <= effective_end_date:
        date_list.append(curr_date)
        curr_date = add_days(curr_date, 1)

    data = []
    for emp_doc in emp_list:
        doj = getdate(emp_doc.date_of_joining) if emp_doc.date_of_joining else None
        relieving = getdate(emp_doc.relieving_date) if emp_doc.relieving_date else None

        for d in date_list:
            if doj and doj > d:
                continue
            if relieving and relieving < d:
                continue
            if resolve_holiday(emp_doc.name, d):
                continue
            if (emp_doc.name, d) in checked_in_set:
                continue

            data.append({
                "employee": emp_doc.name,
                "employee_name": emp_doc.employee_name,
                "log_date": d,
                "day_status": att_status_map.get((emp_doc.name, d), "No Attendance record"),
                "company": emp_doc.company,
                "department": emp_doc.department,
                "branch": emp_doc.branch,
            })

    data.sort(key=lambda r: (r.get("employee_name") or "", r.get("log_date")))
    distinct_emps = {r["employee"] for r in data}
    start_str = format_date(start_date)
    end_str = format_date(effective_end_date)
    msg_text = f"{len(data)} missing check-in days across {len(distinct_emps)} employees from {start_str} to {end_str}."
    if includes_today:
        msg_text += " Includes today - some employees may still check in."

    message = f"""<div style="font-size: 13px; font-weight: 500; color: #334155; padding: 10px 14px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; margin-bottom: 12px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">{msg_text}</div>"""
    return columns, data, message, None
