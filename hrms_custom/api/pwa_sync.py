from __future__ import annotations

import json
from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.model.workflow import apply_workflow
from frappe.utils import cint, flt, format_date, get_datetime, getdate, today
from werkzeug.wrappers import Response

from hrms_custom.api.attendance_report import (
    _build_checkin_log_data,
    _fmt_hms,
    _get_cycle_bounds,
    _resolve_shift_info,
)
from hrms_custom.api.compensatory_leave import (
    _get_employee_for_user,
    approve_compensatory_leave_request,
    get_authorized_employees,
    is_authorized_approver,
    reject_compensatory_leave_request,
)

ALLOWED_TEAM_REQUEST_DOCTYPES = {
    "Leave Application": "tabLeave Application",
    "Attendance Request": "tabAttendance Request",
    "Compensatory Leave Request": "tabCompensatory Leave Request",
}


def _require_authenticated_user() -> str:
    user = frappe.session.user
    if not user or user == "Guest":
        frappe.throw(_("Authentication required"), frappe.AuthenticationError)
    return user


def _has_leave_workflow_state() -> bool:
    return bool(frappe.db.has_column("Leave Application", "workflow_state"))


def _fmt_time_12h(val) -> str:
    if val is None or val == "":
        return ""
    try:
        if isinstance(val, timedelta):
            total_secs = int(val.total_seconds()) % 86400
            h, rem = divmod(total_secs, 3600)
            m = rem // 60
            dt = datetime(2000, 1, 1, h, m)
        elif isinstance(val, datetime):
            dt = val
        else:
            s = str(val).strip()
            if not s:
                return ""
            dt = get_datetime(f"2000-01-01 {s}" if ":" in s and "-" not in s else s)
        return dt.strftime("%I:%M %p")
    except Exception:
        return ""


def _fmt_applied_on(creation_val) -> str:
    if not creation_val:
        return ""
    try:
        d = getdate(creation_val)
        cur_year = getdate(today()).year
        return format_date(d, "dd MMM") if d.year == cur_year else format_date(d, "dd MMM yyyy")
    except Exception:
        return ""


def _get_time_coverage_reason_sets() -> tuple[set[str], set[str]]:
    from_to_reasons = {"Regularization", "On Duty"}
    permission_reasons = {"Late In", "Early Out"}
    if frappe.db.exists("DocType", "Attendance Reason"):
        for row in frappe.get_all(
            "Attendance Reason",
            fields=["name", "attendance_reason_type"],
        ):
            rtype = row.get("attendance_reason_type")
            if rtype in ("Missed Attendance", "On Duty"):
                from_to_reasons.add(row["name"])
            elif rtype == "Permission":
                permission_reasons.add(row["name"])
    return from_to_reasons, permission_reasons


def _get_home_checkin_summary(employee: str | None) -> dict:
    if not employee:
        return {"last_log_type": None, "last_log_time": None, "location": ""}

    latest = frappe.db.get_value(
        "Employee Checkin",
        {"employee": employee},
        ["name", "employee", "log_type", "time", "custom_validated_shift_location", "shift", "device_id", "custom_auto_closed"],
        order_by="time desc",
        as_dict=True,
    )
    if (
        latest
        and latest.log_type == "IN"
        and not cint(latest.get("custom_auto_closed"))
        and latest.get("shift")
        and not frappe.db.get_single_value("HR Settings", "custom_disable_checkout_window_guard")
    ):
        try:
            from hrms_custom.tasks.auto_close_stale_checkins import _close_if_window_passed

            _close_if_window_passed(latest, commit=not frappe.flags.in_test)
            latest = frappe.db.get_value(
                "Employee Checkin",
                {"employee": employee},
                ["name", "employee", "log_type", "time", "custom_validated_shift_location", "shift", "device_id", "custom_auto_closed"],
                order_by="time desc",
                as_dict=True,
            )
        except Exception:
            frappe.log_error(
                title=f"PWA auto-close stale checkin failed: {latest.name}",
                message=frappe.get_traceback(),
            )
    location = ""
    if latest and latest.get("custom_validated_shift_location"):
        location = latest.custom_validated_shift_location

    if not location:
        today_date = getdate(today())
        active_sa = frappe.get_all(
            "Shift Assignment",
            filters={
                "employee": employee,
                "docstatus": 1,
                "status": "Active",
                "start_date": ["<=", today_date],
            },
            fields=["name", "end_date", "shift_location"],
            order_by="start_date desc",
            limit=5,
        )
        for sa in active_sa:
            if not sa.end_date or getdate(sa.end_date) >= today_date:
                if sa.shift_location:
                    location = sa.shift_location
                    break
                if frappe.db.exists("DocType", "Employee Allowed Shift Location Detail"):
                    loc = frappe.db.get_value(
                        "Employee Allowed Shift Location Detail",
                        {"parent": sa.name, "parenttype": "Shift Assignment"},
                        "shift_location",
                        order_by="idx asc",
                    )
                    if loc:
                        location = loc
                        break

    if not location:
        location = frappe.db.get_value("Employee", employee, "branch") or ""

    return {
        "last_log_type": latest.log_type if latest else None,
        "last_log_time": str(latest.time) if (latest and latest.time) else None,
        "location": location or "",
    }


def _build_pending_conditions(has_leave_wf: bool) -> dict[str, str]:
    leave_extra = " AND COALESCE(workflow_state, '') NOT IN ('Rejected', 'Cancelled')" if has_leave_wf else ""
    return {
        "Leave Application": f"docstatus = 0 AND status = 'Open'{leave_extra}",
        "Attendance Request": "docstatus = 0 AND COALESCE(workflow_state, '') NOT IN ('Rejected', 'Cancelled')",
        "Compensatory Leave Request": "docstatus = 0 AND COALESCE(custom_status, '') NOT IN ('Rejected', 'Cancelled', 'Approved')",
    }


def _count_pending_team_requests(authorized_employees: list[str], has_leave_wf: bool) -> int:
    if not authorized_employees:
        return 0
    placeholders = ", ".join(["%s"] * len(authorized_employees))
    pending_conds = _build_pending_conditions(has_leave_wf)
    total = 0
    for doctype, table_name in ALLOWED_TEAM_REQUEST_DOCTYPES.items():
        where_clause = pending_conds[doctype]
        cnt = frappe.db.sql(
            f"""
            SELECT COUNT(*)
            FROM `{table_name}`
            WHERE employee IN ({placeholders})
              AND {where_clause}
            """,
            tuple(authorized_employees),
        )[0][0]
        total += cint(cnt)
    return total


@frappe.whitelist(allow_guest=True)
def get_webmanifest():
    """Serve dynamic Aionion HR Web App Manifest without Frappe JSON envelope."""
    manifest = {
        "name": "Aionion HR",
        "short_name": "Aionion HR",
        "start_url": "/hrms",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#ffffff",
        "lang": "en",
        "scope": "/",
        "description": "Everyday HR & Payroll operations at your fingertips",
        "icons": [
            {
                "src": "/assets/hrms/manifest/manifest-icon-192.maskable.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": "/assets/hrms/manifest/manifest-icon-192.maskable.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "maskable",
            },
            {
                "src": "/assets/hrms/manifest/manifest-icon-512.maskable.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": "/assets/hrms/manifest/manifest-icon-512.maskable.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
    }
    return Response(
        json.dumps(manifest),
        mimetype="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@frappe.whitelist()
def get_pwa_sync_stamp():
    """Return lightweight change stamp, unread notifications, pending team count, and home checkin summary."""
    user = _require_authenticated_user()
    current_employee = _get_employee_for_user(user)
    user_roles = frappe.get_roles(user)
    is_hr_or_admin = user == "Administrator" or "HR Manager" in user_roles or "HR User" in user_roles

    authorized_employees = get_authorized_employees(user)
    has_leave_wf = _has_leave_workflow_state()

    max_timestamps = []
    scoped_employees = list(set(([current_employee] if current_employee else []) + authorized_employees))

    for doctype, table_name in ALLOWED_TEAM_REQUEST_DOCTYPES.items():
        if is_hr_or_admin:
            row = frappe.db.sql(f"SELECT MAX(modified) FROM `{table_name}`")
            if row and row[0][0]:
                max_timestamps.append(str(row[0][0]))
        elif scoped_employees:
            placeholders = ", ".join(["%s"] * len(scoped_employees))
            row = frappe.db.sql(
                f"SELECT MAX(modified) FROM `{table_name}` WHERE employee IN ({placeholders})",
                tuple(scoped_employees),
            )
            if row and row[0][0]:
                max_timestamps.append(str(row[0][0]))

    unread_notifications = 0
    if frappe.db.exists("DocType", "PWA Notification"):
        notif_row = frappe.db.sql(
            """
            SELECT MAX(modified), SUM(CASE WHEN COALESCE(`read`, 0) = 0 THEN 1 ELSE 0 END)
            FROM `tabPWA Notification`
            WHERE to_user = %s
            """,
            (user,),
        )
        if notif_row:
            if notif_row[0][0]:
                max_timestamps.append(str(notif_row[0][0]))
            unread_notifications = cint(notif_row[0][1])

    if current_employee:
        ck_row = frappe.db.sql(
            "SELECT MAX(modified) FROM `tabEmployee Checkin` WHERE employee = %s",
            (current_employee,),
        )
        if ck_row and ck_row[0][0]:
            max_timestamps.append(str(ck_row[0][0]))

    pending_team_count = _count_pending_team_requests(authorized_employees, has_leave_wf)
    stamp = f"{max(max_timestamps) if max_timestamps else '0'}|{unread_notifications}|{pending_team_count}"

    return {
        "stamp": stamp,
        "unread_notifications": unread_notifications,
        "pending_team_count": pending_team_count,
        "home_checkin_summary": _get_home_checkin_summary(current_employee),
    }


def _get_filter_options() -> dict:
    leave_types = frappe.get_all("Leave Type", pluck="name", order_by="name asc")
    reasons_set = set()
    if frappe.db.exists("DocType", "Attendance Reason"):
        for r in frappe.get_all(
            "Attendance Reason",
            filters={"is_active": 1},
            pluck="name",
        ):
            if r:
                reasons_set.add(r)
    for r in frappe.get_all(
        "Attendance Request",
        filters={"reason": ["is", "set"]},
        distinct=True,
        pluck="reason",
    ):
        if r:
            reasons_set.add(r)
    return {
        "leave_types": leave_types,
        "attendance_reasons": sorted(reasons_set),
        "comp_off_types": ["Comp-Off Credit"],
    }


@frappe.whitelist()
def get_team_requests_unified(
    request_type: str | None = None,
    status_filter: str = "Pending",
    sort_order: str = "newest",
    limit: int | str = 30,
    search: str | None = None,
):
    """Unified subordinate request feed across Leave Application, Attendance Request, and Comp-Off Credit."""
    user = _require_authenticated_user()
    current_employee = _get_employee_for_user(user)
    authorized_employees = [e for e in get_authorized_employees(user) if e != current_employee]

    filter_options = _get_filter_options()
    if not authorized_employees:
        return {"items": [], "pending_count": 0, "filter_options": filter_options}

    safe_limit = min(max(cint(limit) or 30, 1), 100)
    status_key = (status_filter or "Pending").strip()
    if status_key not in ("Pending", "Approved", "Rejected", "All"):
        status_key = "Pending"
    order_dir = "ASC" if (sort_order or "").strip().lower() == "oldest" else "DESC"
    req_filter = (request_type or "").strip()
    if req_filter in ("", "All"):
        req_filter = None

    search_term = (search or "").strip()
    like_pattern = None
    if search_term:
        escaped_search = search_term.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        like_pattern = f"%{escaped_search}%"

    has_leave_wf = _has_leave_workflow_state()
    pending_count = _count_pending_team_requests(authorized_employees, has_leave_wf)
    placeholders = ", ".join(["%s"] * len(authorized_employees))

    items = []

    # 1. Leave Applications
    include_leave = req_filter is None or req_filter in filter_options["leave_types"]
    if include_leave:
        wf_select = "workflow_state" if has_leave_wf else "NULL AS workflow_state"
        if status_key == "Pending":
            la_cond = _build_pending_conditions(has_leave_wf)["Leave Application"]
        elif status_key == "Approved":
            la_cond = "docstatus = 1 AND status = 'Approved'"
        elif status_key == "Rejected":
            la_cond = (
                "(status = 'Rejected' OR workflow_state = 'Rejected') AND docstatus != 2"
                if has_leave_wf
                else "status = 'Rejected' AND docstatus != 2"
            )
        else:
            la_cond = "docstatus != 2 AND status != 'Cancelled'"

        params = list(authorized_employees)
        if req_filter:
            la_cond += " AND leave_type = %s"
            params.append(req_filter)
        if like_pattern:
            la_cond += " AND (employee LIKE %s ESCAPE '!' OR employee_name LIKE %s ESCAPE '!')"
            params.extend([like_pattern, like_pattern])
        params.append(safe_limit)

        la_rows = frappe.db.sql(
            f"""
            SELECT name, employee, employee_name, leave_type, posting_date, from_date, to_date,
                   half_day, total_leave_days, status, {wf_select}, docstatus,
                   description, modified, creation
            FROM `tabLeave Application`
            WHERE employee IN ({placeholders})
              AND {la_cond}
            ORDER BY creation {order_dir}
            LIMIT %s
            """,
            tuple(params),
            as_dict=True,
        )
        for r in la_rows:
            eff_status = (r.workflow_state or r.status) if has_leave_wf else r.status
            if eff_status == "Open":
                eff_status = "Pending Approval"
            days_val = flt(r.total_leave_days)
            days_label = f"{days_val:g}d" if days_val else ("0.5d" if cint(r.half_day) else "1d")
            date_lbl = (
                format_date(r.from_date, "dd MMM")
                if str(r.from_date) == str(r.to_date)
                else f"{format_date(r.from_date, 'dd MMM')} – {format_date(r.to_date, 'dd MMM')}"
            )
            items.append({
                "doctype": "Leave Application",
                "name": r.name,
                "employee": r.employee,
                "employee_name": r.employee_name or r.employee,
                "request_type": r.leave_type,
                "sub_label": f"{date_lbl} · {days_label}",
                "from_date": str(r.from_date),
                "to_date": str(r.to_date),
                "total_days": days_val,
                "days_label": days_label,
                "status": eff_status,
                "is_pending": bool(r.docstatus == 0 and r.status == "Open" and eff_status not in ("Rejected", "Cancelled")),
                "leave_balance": None,
                "insufficient_balance": False,
                "applied_on_label": _fmt_applied_on(r.posting_date or r.creation),
                "modified": str(r.modified),
                "creation": str(r.creation),
                "reason_text": r.description or "",
            })

    # 2. Attendance Requests
    include_att = req_filter is None or req_filter in filter_options["attendance_reasons"]
    if include_att:
        if status_key == "Pending":
            ar_cond = _build_pending_conditions(has_leave_wf)["Attendance Request"]
        elif status_key == "Approved":
            ar_cond = "docstatus = 1 AND COALESCE(workflow_state, 'Approved') = 'Approved'"
        elif status_key == "Rejected":
            ar_cond = "workflow_state = 'Rejected' AND docstatus != 2"
        else:
            ar_cond = "docstatus != 2 AND COALESCE(workflow_state, '') != 'Cancelled'"

        params = list(authorized_employees)
        if req_filter:
            ar_cond += " AND reason = %s"
            params.append(req_filter)
        if like_pattern:
            ar_cond += " AND (employee LIKE %s ESCAPE '!' OR employee_name LIKE %s ESCAPE '!')"
            params.extend([like_pattern, like_pattern])
        params.append(safe_limit)

        has_from_time = frappe.db.has_column("Attendance Request", "custom_from_time")
        has_to_time = frappe.db.has_column("Attendance Request", "custom_to_time")
        has_perm_from = frappe.db.has_column("Attendance Request", "custom_permission_from_time")
        has_perm_to = frappe.db.has_column("Attendance Request", "custom_permission_to_time")
        time_cols = (
            "custom_from_time, custom_to_time"
            if (has_from_time and has_to_time)
            else "NULL AS custom_from_time, NULL AS custom_to_time"
        )
        perm_cols = (
            "custom_permission_from_time, custom_permission_to_time"
            if (has_perm_from and has_perm_to)
            else "NULL AS custom_permission_from_time, NULL AS custom_permission_to_time"
        )

        ar_rows = frappe.db.sql(
            f"""
            SELECT name, employee, employee_name, reason, from_date, to_date,
                   half_day, workflow_state, docstatus, explanation, {time_cols}, {perm_cols},
                   modified, creation
            FROM `tabAttendance Request`
            WHERE employee IN ({placeholders})
              AND {ar_cond}
            ORDER BY creation {order_dir}
            LIMIT %s
            """,
            tuple(params),
            as_dict=True,
        )

        checkins_by_emp_date: dict[tuple[str, str], list[dict]] = {}
        if ar_rows:
            ar_emps = list({r.employee for r in ar_rows if r.employee})
            ar_dates = list({str(getdate(r.from_date)) for r in ar_rows if r.from_date})
            if ar_emps and ar_dates:
                emp_ph = ", ".join(["%s"] * len(ar_emps))
                date_ph = ", ".join(["%s"] * len(ar_dates))
                ck_rows = frappe.db.sql(
                    f"""
                    SELECT employee, log_type, time, custom_auto_closed
                    FROM `tabEmployee Checkin`
                    WHERE employee IN ({emp_ph})
                      AND DATE(time) IN ({date_ph})
                    ORDER BY time ASC, creation ASC
                    """,
                    tuple(ar_emps + ar_dates),
                    as_dict=True,
                )
                for ck in ck_rows:
                    ck_key = (ck.employee, str(getdate(ck.time)))
                    checkins_by_emp_date.setdefault(ck_key, []).append(ck)

        from_to_reasons, permission_reasons = _get_time_coverage_reason_sets()

        for r in ar_rows:
            eff_status = r.workflow_state or ("Approved" if r.docstatus == 1 else "Pending Approval")
            date_lbl = (
                format_date(r.from_date, "dd MMM")
                if str(r.from_date) == str(r.to_date)
                else f"{format_date(r.from_date, 'dd MMM')} – {format_date(r.to_date, 'dd MMM')}"
            )
            half_part = " · 0.5d" if cint(r.half_day) else ""

            day_punches = checkins_by_emp_date.get((r.employee, str(getdate(r.from_date))), [])
            first_in = next((p for p in day_punches if p.log_type == "IN"), None)
            real_out = None
            auto_out = None
            for p in reversed(day_punches):
                if p.log_type == "OUT":
                    if cint(p.custom_auto_closed):
                        if auto_out is None:
                            auto_out = p
                    else:
                        if real_out is None:
                            real_out = p

            in_str = _fmt_time_12h(first_in.time) if first_in else ""
            real_out_str = _fmt_time_12h(real_out.time) if real_out else ""
            auto_out_str = _fmt_time_12h(auto_out.time) if auto_out else ""

            if in_str and real_out_str:
                punch_summary = f"In {in_str} · Out {real_out_str}"
            elif in_str and auto_out_str:
                punch_summary = f"In {in_str} · Out {auto_out_str} (Auto)"
            elif in_str:
                punch_summary = f"In {in_str} · No Out"
            elif real_out_str:
                punch_summary = f"No In · Out {real_out_str}"
            elif auto_out_str:
                punch_summary = f"No In · Out {auto_out_str} (Auto)"
            else:
                punch_summary = "No check-ins"

            has_time_coverage = False
            applied_time_label = ""
            if r.reason in from_to_reasons:
                f_t = _fmt_time_12h(r.custom_from_time)
                t_t = _fmt_time_12h(r.custom_to_time)
                if f_t and t_t:
                    has_time_coverage = True
                    applied_time_label = f"{f_t} – {t_t}"
            elif r.reason in permission_reasons:
                p_f = _fmt_time_12h(r.custom_permission_from_time)
                p_t = _fmt_time_12h(r.custom_permission_to_time)
                if p_f and p_t:
                    has_time_coverage = True
                    applied_time_label = f"{p_f} – {p_t}"

            items.append({
                "doctype": "Attendance Request",
                "name": r.name,
                "employee": r.employee,
                "employee_name": r.employee_name or r.employee,
                "request_type": r.reason or "Attendance Request",
                "sub_label": f"{date_lbl}{half_part}",
                "from_date": str(r.from_date),
                "to_date": str(r.to_date),
                "total_days": 0.5 if cint(r.half_day) else 1.0,
                "days_label": "0.5d" if cint(r.half_day) else "1d",
                "status": eff_status,
                "is_pending": bool(r.docstatus == 0 and eff_status not in ("Rejected", "Cancelled", "Approved")),
                "leave_balance": None,
                "insufficient_balance": False,
                "punch_summary": punch_summary,
                "has_time_coverage": has_time_coverage,
                "applied_time_label": applied_time_label,
                "applied_on_label": _fmt_applied_on(r.creation),
                "modified": str(r.modified),
                "creation": str(r.creation),
                "reason_text": r.explanation or "",
            })

    # 3. Compensatory Leave Requests
    include_comp = req_filter is None or req_filter == "Comp-Off Credit"
    if include_comp:
        if status_key == "Pending":
            cl_cond = _build_pending_conditions(has_leave_wf)["Compensatory Leave Request"]
        elif status_key == "Approved":
            cl_cond = "docstatus = 1 OR custom_status = 'Approved'"
        elif status_key == "Rejected":
            cl_cond = "custom_status = 'Rejected' AND docstatus != 2"
        else:
            cl_cond = "docstatus != 2 AND COALESCE(custom_status, '') != 'Cancelled'"

        params = list(authorized_employees)
        if like_pattern:
            cl_cond += " AND (employee LIKE %s ESCAPE '!' OR employee_name LIKE %s ESCAPE '!')"
            params.extend([like_pattern, like_pattern])
        params.append(safe_limit)
        cl_rows = frappe.db.sql(
            f"""
            SELECT name, employee, employee_name, leave_type, work_from_date, work_end_date,
                   half_day, docstatus, custom_status, reason, modified, creation
            FROM `tabCompensatory Leave Request`
            WHERE employee IN ({placeholders})
              AND {cl_cond}
            ORDER BY creation {order_dir}
            LIMIT %s
            """,
            tuple(params),
            as_dict=True,
        )
        for r in cl_rows:
            eff_status = r.custom_status or ("Approved" if r.docstatus == 1 else "Pending Approval")
            date_lbl = (
                format_date(r.work_from_date, "dd MMM")
                if str(r.work_from_date) == str(r.work_end_date)
                else f"{format_date(r.work_from_date, 'dd MMM')} – {format_date(r.work_end_date, 'dd MMM')}"
            )
            days_lbl = "0.5d" if cint(r.half_day) else "1d"
            items.append({
                "doctype": "Compensatory Leave Request",
                "name": r.name,
                "employee": r.employee,
                "employee_name": r.employee_name or r.employee,
                "request_type": "Comp-Off Credit",
                "sub_label": f"{date_lbl} · {days_lbl}",
                "from_date": str(r.work_from_date),
                "to_date": str(r.work_end_date),
                "total_days": 0.5 if cint(r.half_day) else 1.0,
                "days_label": days_lbl,
                "status": eff_status,
                "is_pending": bool(r.docstatus == 0 and eff_status not in ("Rejected", "Cancelled", "Approved")),
                "leave_balance": None,
                "insufficient_balance": False,
                "applied_on_label": _fmt_applied_on(r.posting_date or r.creation),
                "modified": str(r.modified),
                "creation": str(r.creation),
                "reason_text": r.reason or "",
            })

    items.sort(key=lambda x: x["creation"], reverse=(order_dir == "DESC"))
    items = items[:safe_limit]

    # Populate leave balances strictly on pending Leave Application rows (deduped)
    pending_leave_items = [it for it in items if it["doctype"] == "Leave Application" and it["is_pending"]]
    if pending_leave_items:
        from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on

        lwp_map = {
            lt.name: cint(lt.is_lwp)
            for lt in frappe.get_all("Leave Type", fields=["name", "is_lwp"])
        }
        bal_cache: dict[tuple[str, str, str], float] = {}
        for it in pending_leave_items:
            if lwp_map.get(it["request_type"]):
                continue
            key = (it["employee"], it["request_type"], it["from_date"])
            if key not in bal_cache:
                try:
                    bal_cache[key] = flt(get_leave_balance_on(it["employee"], it["request_type"], it["from_date"]), 2)
                except Exception:
                    bal_cache[key] = 0.0
            bal = bal_cache[key]
            it["leave_balance"] = bal
            it["insufficient_balance"] = bool(flt(it["total_days"]) > bal)

    return {
        "items": items,
        "pending_count": pending_count,
        "filter_options": filter_options,
    }


@frappe.whitelist()
def action_team_request(
    doctype: str,
    docname: str,
    action: str,
    reason: str | None = None,
    expected_modified: str | None = None,
):
    """Unified, locked server action to Approve or Reject subordinate requests from Team Requests."""
    user = _require_authenticated_user()
    if doctype not in ALLOWED_TEAM_REQUEST_DOCTYPES:
        frappe.throw(_("Unsupported document type"), frappe.ValidationError)
    if action not in ("Approve", "Reject"):
        frappe.throw(_("Unsupported action"), frappe.ValidationError)
    if not docname:
        frappe.throw(_("Document name is mandatory"), frappe.ValidationError)

    if doctype == "Compensatory Leave Request":
        if action == "Approve":
            return approve_compensatory_leave_request(docname=docname, expected_modified=expected_modified)
        return reject_compensatory_leave_request(docname=docname, reason=reason)

    table_name = ALLOWED_TEAM_REQUEST_DOCTYPES[doctype]
    frappe.db.sql(f"SELECT name FROM `{table_name}` WHERE name = %s FOR UPDATE", (docname,))
    doc = frappe.get_doc(doctype, docname)

    current_employee = _get_employee_for_user(user)
    if current_employee and doc.employee == current_employee and user != "Administrator":
        frappe.throw(_("Self-approval or self-rejection is not allowed."), frappe.PermissionError)

    if not is_authorized_approver(doc.employee, user=user):
        frappe.throw(_("You are not permitted to action this request."), frappe.PermissionError)

    if expected_modified and str(doc.modified) != str(expected_modified):
        frappe.throw(
            _("This request was modified while you were reviewing it. Please refresh and try again."),
            frappe.ValidationError,
        )

    if doc.docstatus != 0:
        frappe.throw(_("This request has already been processed."))

    if doctype == "Attendance Request":
        if getattr(doc, "workflow_state", None) in ("Approved", "Rejected", "Cancelled"):
            frappe.throw(_("This request has already been processed."))
        if reason and str(reason).strip():
            doc.add_comment("Comment", text=_("Rejection Reason: {0}").format(str(reason).strip()) if action == "Reject" else str(reason).strip())
        # Workflow state transition calls validate/before_submit including payroll lock & quota checks.
        try:
            apply_workflow(doc, action)
        except frappe.PermissionError:
            # Explicit manager authorization already verified above; run with submit rights for reports_to approvers lacking DocPerm.
            if not frappe.has_permission(doctype, "write", doc=doc):
                doc.flags.ignore_permissions = True
            apply_workflow(doc, action)
        return {"status": "Approved" if action == "Approve" else "Rejected", "doctype": doctype, "docname": doc.name}

    # Leave Application (does NOT have a Workflow; CustomLeaveApplication._auto_submit_after_decision may submit on save)
    if doc.status != "Open":
        frappe.throw(_("This Leave Application has already been processed."))

    target_status = "Approved" if action == "Approve" else "Rejected"
    doc.status = target_status
    if reason and str(reason).strip():
        doc.add_comment("Comment", text=_("Rejection Reason: {0}").format(str(reason).strip()) if action == "Reject" else str(reason).strip())

    # Preserve permission checks unless authorized leave approver/reports_to lacks write/submit DocPerm.
    if not frappe.has_permission(doc=doc, ptype="write") or not frappe.has_permission(doc=doc, ptype="submit"):
        doc.flags.ignore_permissions = True

    doc.save()
    if doc.docstatus == 0:
        doc.submit()

    return {"status": target_status, "doctype": doctype, "docname": doc.name}


@frappe.whitelist()
def get_my_checkin_day(date: str | None = None):
    """Fetch own daily check-in/out logs and payroll deduction explanation without leaking shift timings."""
    user = _require_authenticated_user()
    employee = _get_employee_for_user(user)
    if not employee:
        frappe.throw(_("No Employee linked to your user account."), frappe.ValidationError)

    date_obj = getdate(date) if date else getdate(today())
    if date_obj > getdate(today()):
        return {
            "date": str(date_obj),
            "is_future": True,
            "attendance_status": "Upcoming",
            "first_in": None,
            "last_out": None,
            "last_out_auto_closed": False,
            "total_duration": None,
            "effective_duration": None,
            "payroll_impact": {"label": "Upcoming", "tone": "gray"},
            "explanation_summary": "Future date",
            "leaves": [],
            "requests": [],
            "logs": [],
        }

    data = _build_checkin_log_data(employee, date_obj)
    # Remove raw shift name / start-end times per UI requirement.
    data.pop("shift_info", None)
    data["date"] = str(date_obj)
    data["is_future"] = False
    return data


@frappe.whitelist()
def get_my_attendance_cycle_summary(ref_date: str | None = None):
    """Return 26th-25th cycle calendar statuses, legend counts, grace balance, and LOP summary without shift name/times."""
    user = _require_authenticated_user()
    employee = _get_employee_for_user(user)
    if not employee:
        frappe.throw(_("No Employee linked to your user account."), frappe.ValidationError)

    today_obj = getdate(today())
    target_ref = getdate(ref_date) if ref_date else today_obj
    c_start, c_end = _get_cycle_bounds(target_ref)

    prev_ref = c_start - timedelta(days=1)
    next_ref = c_end + timedelta(days=1)
    cycle_label = f"{c_start.strftime('%d %b')} – {c_end.strftime('%d %b %Y')}"

    shift_ref_date = min(c_end, today_obj)
    shift_info = _resolve_shift_info(employee, shift_ref_date)
    grace_enabled = bool(shift_info and cint(shift_info.get("enable_late_entry_marking")) == 1)
    max_grace_days = cint(shift_info.get("max_grace_days")) if grace_enabled else 0

    lop_cutoff_time = None
    if grace_enabled and shift_info.get("lop_cutoff"):
        lop_cutoff_time = shift_info["lop_cutoff"]

    attendances = frappe.get_all(
        "Attendance",
        filters={
            "employee": employee,
            "attendance_date": ["between", [c_start, c_end]],
            "docstatus": 1,
        },
        fields=[
            "name",
            "attendance_date",
            "status",
            "shift",
            "half_day_status",
            "leave_type",
            "in_time",
            "custom_late_grace_used",
            "custom_late_lop_applied",
            "custom_absent_due_to_missing_checkout",
        ],
    )
    att_by_date = {getdate(a.attendance_date): a for a in attendances}

    lwp_types = set(
        frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name")
    )

    # Pre-fetch holidays/weekly offs for the cycle (supporting HRMS Holiday List Assignment)
    emp_hlist = frappe.db.get_value("Employee", employee, ["holiday_list", "company", "date_of_joining"], as_dict=True)
    hlist = None
    try:
        from hrms.utils.holiday_list import get_holiday_list_for_employee
        hlist = get_holiday_list_for_employee(employee, as_on=shift_ref_date, raise_exception=False)
    except Exception:
        hlist = None
    if not hlist and emp_hlist:
        hlist = emp_hlist.holiday_list
    if not hlist and emp_hlist and emp_hlist.company:
        hlist = frappe.db.get_value("Company", emp_hlist.company, "default_holiday_list")

    holiday_dates = set()
    if hlist:
        for hd in frappe.get_all(
            "Holiday",
            filters={"parent": hlist, "holiday_date": ["between", [c_start, c_end]]},
            pluck="holiday_date",
        ):
            holiday_dates.add(getdate(hd))

    grace_used = 0
    exceeded_grace_count = 0
    above_time_limit_count = 0
    missing_checkout_lop_count = 0
    absent_lwp_days = 0.0

    legend_counts = {
        "present": 0,
        "grace": 0,
        "lop": 0,
        "leave": 0,
        "absent": 0,
        "wo": 0,
    }
    day_statuses = {}

    cur = c_start
    while cur <= c_end:
        d_str = str(cur)
        if cur > today_obj:
            day_statuses[d_str] = {"kind": "future", "label": "Upcoming"}
            cur += timedelta(days=1)
            continue

        if emp_hlist and emp_hlist.date_of_joining and cur < getdate(emp_hlist.date_of_joining):
            day_statuses[d_str] = {"kind": "future", "label": "Before Joining"}
            cur += timedelta(days=1)
            continue

        att = att_by_date.get(cur)
        if not att:
            if cur in holiday_dates:
                day_statuses[d_str] = {"kind": "wo", "label": "WO / Holiday"}
                legend_counts["wo"] += 1
            else:
                day_statuses[d_str] = {"kind": "none", "label": "No Log"}
            cur += timedelta(days=1)
            continue

        is_lwp = bool(att.leave_type and att.leave_type in lwp_types)
        is_grace = cint(att.custom_late_grace_used) == 1
        is_late_lop = cint(att.custom_late_lop_applied) == 1
        is_missing_co = cint(att.custom_absent_due_to_missing_checkout) == 1

        if is_grace:
            grace_used += 1

        if is_late_lop:
            in_hms = _fmt_hms(att.in_time)
            day_shift_info = _resolve_shift_info(employee, cur, att.shift) if att.shift else shift_info
            day_cutoff = day_shift_info.get("lop_cutoff") if day_shift_info else lop_cutoff_time
            if in_hms and day_cutoff and in_hms > day_cutoff:
                above_time_limit_count += 1
            else:
                exceeded_grace_count += 1

        if is_missing_co and att.status == "Half Day":
            missing_checkout_lop_count += 1

        # Classify strictly: paid Half-Day leave with 0 LOP goes to 'leave', never 'lop'
        if att.status == "On Leave":
            if is_lwp:
                absent_lwp_days += 1.0
                kind, label = "absent", "Absent / LWP"
            else:
                kind, label = "leave", f"On Leave ({att.leave_type})" if att.leave_type else "On Leave"
        elif att.status == "Absent":
            absent_lwp_days += 1.0
            kind, label = "absent", "Absent"
        elif att.status == "Half Day":
            if is_lwp:
                absent_lwp_days += 0.5
                kind, label = "lop", "Half-Day LWP"
            elif att.half_day_status == "Absent" or is_late_lop or is_missing_co:
                if att.half_day_status == "Absent" and not is_late_lop and not is_missing_co:
                    absent_lwp_days += 0.5
                kind, label = "lop", "Half-Day LOP"
            elif att.leave_type:
                kind, label = "leave", f"Half-Day {att.leave_type}"
            else:
                kind, label = "lop", "Half-Day LOP"
        elif att.status == "Work From Home":
            kind, label = "leave", "Work From Home"
        elif is_grace and grace_enabled:
            kind, label = "grace", "Present (Grace)"
        else:
            kind, label = "present", "Present"

        legend_counts[kind] += 1
        day_statuses[d_str] = {"kind": kind, "label": label}
        cur += timedelta(days=1)

    grace_remaining = max(0, max_grace_days - grace_used) if grace_enabled else 0

    return {
        "cycle_start": str(c_start),
        "cycle_end": str(c_end),
        "cycle_label": cycle_label,
        "prev_ref_date": str(prev_ref),
        "next_ref_date": str(next_ref),
        "grace_enabled": grace_enabled,
        "grace_used": grace_used,
        "max_grace_days": max_grace_days,
        "grace_remaining": grace_remaining,
        "exceeded_grace_count": exceeded_grace_count,
        "exceeded_grace_lop_days": round(exceeded_grace_count * 0.5, 1),
        "above_time_limit_count": above_time_limit_count,
        "above_time_limit_lop_days": round(above_time_limit_count * 0.5, 1),
        "missing_checkout_lop_days": round(missing_checkout_lop_count * 0.5, 1),
        "absent_lwp_days": round(absent_lwp_days, 1),
        "legend_counts": legend_counts,
        "day_statuses": day_statuses,
    }


@frappe.whitelist()
def get_my_checkin_history_grouped(limit_days: int | str = 30, offset_days: int | str = 0) -> dict:
    """Return the logged-in employee's Employee Checkin punches grouped date-wise (newest date first)."""
    user = _require_authenticated_user()
    current_employee = _get_employee_for_user(user)
    if not current_employee:
        return {"days": [], "has_more": False}

    safe_limit = min(max(cint(limit_days) or 30, 1), 90)
    safe_offset = max(cint(offset_days) or 0, 0)

    date_rows = frappe.db.sql(
        """
        SELECT DISTINCT DATE(time) AS log_date
        FROM `tabEmployee Checkin`
        WHERE employee = %s
        ORDER BY log_date DESC
        LIMIT %s OFFSET %s
        """,
        (current_employee, safe_limit + 1, safe_offset),
        as_dict=True,
    )
    has_more = len(date_rows) > safe_limit
    target_dates = [str(r.log_date) for r in date_rows[:safe_limit] if r.log_date]
    if not target_dates:
        return {"days": [], "has_more": False}

    placeholders = ", ".join(["%s"] * len(target_dates))
    checkin_rows = frappe.db.sql(
        f"""
        SELECT name, log_type, time, custom_validated_shift_location, device_id, custom_auto_closed
        FROM `tabEmployee Checkin`
        WHERE employee = %s
          AND DATE(time) IN ({placeholders})
        ORDER BY time ASC, creation ASC
        """,
        tuple([current_employee] + target_dates),
        as_dict=True,
    )

    by_date: dict[str, list[dict]] = {}
    for row in checkin_rows:
        d_str = str(getdate(row.time))
        by_date.setdefault(d_str, []).append(row)

    days_out = []
    for d_str in target_dates:
        day_rows = by_date.get(d_str, [])
        punches = []
        paired_seconds = 0.0
        open_in_dt = None

        for row in day_rows:
            dt = get_datetime(row.time)
            if row.log_type == "IN":
                if open_in_dt is None:
                    open_in_dt = dt
            elif row.log_type == "OUT" and open_in_dt is not None:
                diff = (dt - open_in_dt).total_seconds()
                if diff > 0:
                    paired_seconds += diff
                open_in_dt = None

            punches.append({
                "name": row.name,
                "log_type": row.log_type,
                "time_str": _fmt_time_12h(row.time),
                "location": row.custom_validated_shift_location or row.device_id or "—",
                "custom_auto_closed": cint(row.custom_auto_closed),
            })

        if paired_seconds > 0:
            total_mins = int(round(paired_seconds / 60.0))
            hrs, rem_mins = divmod(total_mins, 60)
            span_label = f"{hrs}h {rem_mins:02d}m" if hrs else f"{rem_mins}m"
        else:
            span_label = "—"

        days_out.append({
            "date": d_str,
            "date_label": format_date(d_str, "EEE, dd MMM yyyy"),
            "punch_count": len(punches),
            "span_label": span_label,
            "punches": punches,
        })

    return {"days": days_out, "has_more": has_more}
