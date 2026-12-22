import frappe
from frappe import _
from datetime import datetime, timedelta
from frappe.utils import cint, flt, getdate, today
from hrms_custom.api.attendance_report import _build_checkin_log_data
from hrms_custom.hrms_custom.report.consolidated_attendance_sheet.consolidated_attendance_sheet import (
    _get_downward_chain,
)


def _format_duration(total_seconds):
    if total_seconds < 0:
        total_seconds = 0
    total_minutes = int(total_seconds // 60)
    hours = total_minutes // 60
    mins = total_minutes % 60
    if hours > 0:
        return f"{hours}h {mins}m"
    return f"{mins}m"


def _format_time_str(t):
    if isinstance(t, timedelta):
        total_seconds = int(t.total_seconds())
        hours = (total_seconds // 3600) % 24
        minutes = (total_seconds % 3600) // 60
        dt = datetime(2000, 1, 1, hours, minutes)
        return dt.strftime("%I:%M %p")
    elif isinstance(t, datetime):
        return t.strftime("%I:%M %p")
    elif hasattr(t, "strftime"):
        return t.strftime("%I:%M %p")
    return str(t)


def _get_manager_employee(user=None):
    user = user or frappe.session.user
    if not user or user == "Guest":
        return None
    mgr = frappe.db.get_value(
        "Employee",
        {"user_id": user, "status": "Active"},
        ["name", "employee_name", "company"],
        as_dict=True,
    )
    if not mgr:
        mgr = frappe.db.get_value(
            "Employee",
            {"user_id": user},
            ["name", "employee_name", "company"],
            as_dict=True,
        )
    return mgr


def _get_downward_hierarchy(manager_emp_id):
    """Cycle-safe BFS through Employee.reports_to tracking depth and parent manager."""
    visited = {manager_emp_id}
    frontier = [manager_emp_id]
    nodes = []
    depth = 1

    while frontier:
        rows = frappe.get_all(
            "Employee",
            filters={"reports_to": ["in", frontier], "status": "Active"},
            fields=["name", "employee_name", "designation", "image", "reports_to"],
            order_by="employee_name asc",
        )
        next_frontier = []
        for r in rows:
            if r.name in visited:
                continue
            visited.add(r.name)
            next_frontier.append(r.name)
            nodes.append({
                "employee": r.name,
                "employee_name": r.employee_name,
                "designation": r.designation or "",
                "image": r.image or None,
                "reports_to": r.reports_to,
                "depth": depth,
                "level": "direct" if depth == 1 else "indirect",
            })
        frontier = next_frontier
        depth += 1

    direct_count = sum(1 for n in nodes if n["depth"] == 1)
    indirect_count = sum(1 for n in nodes if n["depth"] >= 2)
    return nodes, direct_count, indirect_count


@frappe.whitelist()
def is_team_manager():
    """Check if the currently logged-in user manages at least one employee in their downline."""
    user = frappe.session.user
    if not user or user == "Guest":
        return False

    emp_name = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
    if not emp_name:
        emp_name = frappe.db.get_value("Employee", {"user_id": user}, "name")

    if not emp_name:
        return False

    downline = _get_downward_chain(emp_name)
    return bool(len(downline) > 0)


@frappe.whitelist()
def get_team_attendance_status(date=None):
    """
    Get attendance status for all active employees in the calling manager's downline for a given date.
    Computes Direct vs Indirect reporting counts from the full active hierarchy, classifies daily
    attendance (On Time, Late In, Not Yet In, On Leave / WFH, Absent), and respects
    Shift Type.enable_late_entry_marking == 0.
    """
    user = frappe.session.user
    if not user or user == "Guest":
        frappe.throw(_("Authentication required"), frappe.AuthenticationError)

    manager_emp = _get_manager_employee(user)
    target_date = getdate(date) if date else getdate(today())
    is_today = target_date == getdate(today())

    empty_counts = {
        "not_yet_in": 0,
        "late_in": 0,
        "on_time": 0,
        "on_leave_wfh": 0,
        "absent": 0,
        "total": 0,
    }

    if not manager_emp:
        return {
            "is_manager": False,
            "date": str(target_date),
            "is_today": is_today,
            "direct_count": 0,
            "indirect_count": 0,
            "message": _("No employee record associated with current user."),
            "counts": empty_counts,
            "employees": [],
        }

    hierarchy_nodes, direct_count, indirect_count = _get_downward_hierarchy(manager_emp.name)
    if not hierarchy_nodes:
        return {
            "is_manager": False,
            "date": str(target_date),
            "is_today": is_today,
            "direct_count": 0,
            "indirect_count": 0,
            "message": _("No direct or indirect reports found for this manager."),
            "counts": empty_counts,
            "employees": [],
        }

    hierarchy_map = {n["employee"]: n for n in hierarchy_nodes}
    downline_emp_ids = list(hierarchy_map.keys())

    employees = frappe.get_all(
        "Employee",
        filters={"name": ["in", downline_emp_ids], "status": "Active"},
        fields=[
            "name",
            "employee_name",
            "designation",
            "image",
            "company",
            "default_shift",
            "holiday_list",
            "date_of_joining",
            "relieving_date",
        ],
        order_by="employee_name asc",
    )

    company_default_holidays = {}
    holiday_dates_cache = {}

    shift_assignments = frappe.get_all(
        "Shift Assignment",
        filters={
            "employee": ["in", downline_emp_ids],
            "docstatus": 1,
            "status": "Active",
            "start_date": ["<=", target_date],
        },
        fields=["employee", "shift_type", "start_date", "end_date"],
        order_by="start_date desc",
    )
    emp_shift_map = {}
    for sa in shift_assignments:
        if sa.employee not in emp_shift_map:
            if not sa.end_date or getdate(sa.end_date) >= target_date:
                emp_shift_map[sa.employee] = sa.shift_type

    all_shift_types = frappe.get_all(
        "Shift Type",
        fields=["name", "start_time", "end_time", "enable_late_entry_marking", "late_entry_grace_period"],
    )
    shift_type_map = {st.name: st for st in all_shift_types}

    start_dt = datetime.combine(target_date, datetime.min.time())
    end_dt = datetime.combine(target_date, datetime.max.time())

    checkins = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": ["in", downline_emp_ids],
            "time": ["between", [start_dt, end_dt]],
        },
        fields=["name", "employee", "log_type", "time", "shift", "shift_start"],
        order_by="time asc",
    )
    emp_checkins_map = {}
    for c in checkins:
        emp_checkins_map.setdefault(c.employee, []).append(c)

    attendances = frappe.get_all(
        "Attendance",
        filters={
            "employee": ["in", downline_emp_ids],
            "attendance_date": target_date,
            "docstatus": 1,
        },
        fields=["name", "employee", "status", "leave_type", "shift", "in_time", "out_time", "late_entry"],
    )
    emp_attendance_map = {att.employee: att for att in attendances}

    leave_apps = frappe.get_all(
        "Leave Application",
        filters={
            "employee": ["in", downline_emp_ids],
            "docstatus": 1,
            "status": "Approved",
            "from_date": ["<=", target_date],
            "to_date": [">=", target_date],
        },
        fields=["employee", "leave_type", "half_day"],
    )
    approved_leave_map = {la.employee: la for la in leave_apps}

    wfh_requests = frappe.get_all(
        "Attendance Request",
        filters={
            "employee": ["in", downline_emp_ids],
            "docstatus": 1,
            "reason": ["in", ["Work From Home", "WFH"]],
            "from_date": ["<=", target_date],
            "to_date": [">=", target_date],
        },
        fields=["employee", "reason", "half_day", "half_day_date"],
    )
    wfh_emp_set = {
        w.employee
        for w in wfh_requests
        if not (cint(w.half_day) and (not w.half_day_date or getdate(w.half_day_date) == target_date))
    }

    def _is_holiday_or_wo(emp_obj):
        hlist = None
        try:
            from hrms.utils.holiday_list import get_holiday_list_for_employee
            hlist = get_holiday_list_for_employee(emp_obj.name, as_on=target_date, raise_exception=False)
        except Exception:
            hlist = None
        if not hlist:
            hlist = emp_obj.holiday_list
        if not hlist and emp_obj.company:
            if emp_obj.company not in company_default_holidays:
                company_default_holidays[emp_obj.company] = frappe.db.get_value(
                    "Company", emp_obj.company, "default_holiday_list"
                )
            hlist = company_default_holidays[emp_obj.company]
        if not hlist:
            return False
        if hlist not in holiday_dates_cache:
            holiday_dates_cache[hlist] = {
                getdate(d)
                for d in frappe.get_all("Holiday", filters={"parent": hlist}, pluck="holiday_date")
            }
        return target_date in holiday_dates_cache[hlist]

    result_employees = []

    for emp in employees:
        emp_id = emp.name
        if emp.date_of_joining and getdate(emp.date_of_joining) > target_date:
            continue
        if emp.relieving_date and getdate(emp.relieving_date) < target_date:
            continue

        h_node = hierarchy_map.get(emp_id, {})
        base_info = {
            "employee": emp_id,
            "employee_name": emp.employee_name,
            "designation": emp.designation or "",
            "image": emp.image or None,
            "reporting_level": h_node.get("level", "direct"),
            "reports_to": h_node.get("reports_to"),
        }

        att_record = emp_attendance_map.get(emp_id)
        emp_ckins = emp_checkins_map.get(emp_id, [])

        last_out = None
        for ck in reversed(emp_ckins):
            if ck.log_type == "OUT":
                last_out = ck
                break
        checkout_time_str = _format_time_str(last_out.time) if last_out else (
            _format_time_str(att_record.out_time) if (att_record and att_record.out_time) else ""
        )

        # Check approved Full-Day Leave / WFH first (half-day leave employees still check in)
        la = approved_leave_map.get(emp_id)
        if la and not cint(la.half_day):
            result_employees.append({
                **base_info,
                "category": "On Leave / WFH",
                "status_badge": f"On Leave · {la.leave_type}" if la.leave_type else "On Leave",
                "time_detail": la.leave_type or "Approved Leave",
                "checkin_time": "",
                "checkout_time": "",
                "expected_time": "",
                "late_by": "",
            })
            continue

        if emp_id in wfh_emp_set or (att_record and att_record.status == "Work From Home"):
            first_in_wfh = next((c for c in emp_ckins if c.log_type == "IN"), None)
            cin_str = _format_time_str(first_in_wfh.time) if first_in_wfh else ""
            result_employees.append({
                **base_info,
                "category": "On Leave / WFH",
                "status_badge": "WFH",
                "time_detail": f"WFH · {cin_str}" if cin_str else "Work From Home",
                "checkin_time": cin_str,
                "checkout_time": checkout_time_str,
                "expected_time": "",
                "late_by": "",
            })
            continue

        if att_record and att_record.status == "On Leave":
            result_employees.append({
                **base_info,
                "category": "On Leave / WFH",
                "status_badge": f"On Leave · {att_record.leave_type}" if att_record.leave_type else "On Leave",
                "time_detail": att_record.leave_type or "On Leave",
                "checkin_time": "",
                "checkout_time": "",
                "expected_time": "",
                "late_by": "",
            })
            continue

        shift_name = emp_shift_map.get(emp_id) or emp.default_shift or "GENERAL SHIFT"
        st_obj = shift_type_map.get(shift_name)
        start_time_delta = st_obj.start_time if (st_obj and st_obj.start_time is not None) else timedelta(hours=9)
        expected_start_dt = datetime.combine(target_date, datetime.min.time()) + start_time_delta
        expected_time_str = _format_time_str(start_time_delta)

        # Exclude morning OUT punches belonging to yesterday's night shift, and never promote OUT to first_in
        day_ckins = [
            ck for ck in emp_ckins
            if not (ck.get("shift_start") and getdate(ck.shift_start) != target_date)
        ]
        first_in = next((ck for ck in day_ckins if ck.log_type == "IN"), None)

        # Case A: Checkin exists -> On Time or Late In (respecting enable_late_entry_marking == 0)
        if first_in:
            checkin_time = first_in.time
            shift_start_dt = first_in.shift_start or expected_start_dt
            checkin_time_str = _format_time_str(checkin_time)

            ck_st_obj = shift_type_map.get(first_in.shift) or st_obj
            late_marking_enabled = bool(ck_st_obj and cint(getattr(ck_st_obj, "enable_late_entry_marking", 0)) == 1)

            if not late_marking_enabled:
                result_employees.append({
                    **base_info,
                    "category": "On Time",
                    "status_badge": f"On Time · {checkin_time_str}",
                    "time_detail": f"In {checkin_time_str}" + (f" · Out {checkout_time_str}" if checkout_time_str else ""),
                    "checkin_time": checkin_time_str,
                    "checkout_time": checkout_time_str,
                    "expected_time": expected_time_str,
                    "late_by": "",
                })
                continue

            grace_mins = cint(getattr(ck_st_obj, "late_entry_grace_period", 0))
            grace_cutoff_dt = shift_start_dt + timedelta(minutes=grace_mins)

            if checkin_time < grace_cutoff_dt:
                result_employees.append({
                    **base_info,
                    "category": "On Time",
                    "status_badge": f"On Time · {checkin_time_str}",
                    "time_detail": f"In {checkin_time_str}" + (f" · Out {checkout_time_str}" if checkout_time_str else ""),
                    "checkin_time": checkin_time_str,
                    "checkout_time": checkout_time_str,
                    "expected_time": expected_time_str,
                    "late_by": "",
                })
            else:
                diff_sec = (checkin_time - shift_start_dt).total_seconds()
                late_dur = _format_duration(diff_sec)
                result_employees.append({
                    **base_info,
                    "category": "Late In",
                    "status_badge": f"Late · {late_dur}",
                    "time_detail": f"In {checkin_time_str}" + (f" · Out {checkout_time_str}" if checkout_time_str else ""),
                    "checkin_time": checkin_time_str,
                    "checkout_time": checkout_time_str,
                    "expected_time": expected_time_str,
                    "late_by": late_dur,
                })
            continue

        # Case B: Attendance record Present/Half Day with in_time
        if att_record and att_record.status in ("Present", "Half Day") and att_record.in_time:
            raw_in = att_record.in_time
            if isinstance(raw_in, timedelta):
                checkin_dt = datetime.combine(target_date, datetime.min.time()) + raw_in
            elif isinstance(raw_in, datetime):
                checkin_dt = raw_in
            else:
                checkin_dt = expected_start_dt

            att_st_obj = shift_type_map.get(att_record.shift) or st_obj
            late_marking_enabled = bool(att_st_obj and cint(getattr(att_st_obj, "enable_late_entry_marking", 0)) == 1)
            checkin_time_str = _format_time_str(checkin_dt)

            if not late_marking_enabled:
                result_employees.append({
                    **base_info,
                    "category": "On Time",
                    "status_badge": f"On Time · {checkin_time_str}",
                    "time_detail": f"In {checkin_time_str}" + (f" · Out {checkout_time_str}" if checkout_time_str else ""),
                    "checkin_time": checkin_time_str,
                    "checkout_time": checkout_time_str,
                    "expected_time": expected_time_str,
                    "late_by": "",
                })
                continue

            grace_mins = cint(getattr(att_st_obj, "late_entry_grace_period", 0))
            grace_cutoff_dt = expected_start_dt + timedelta(minutes=grace_mins)

            if checkin_dt < grace_cutoff_dt:
                result_employees.append({
                    **base_info,
                    "category": "On Time",
                    "status_badge": f"On Time · {checkin_time_str}",
                    "time_detail": f"In {checkin_time_str}" + (f" · Out {checkout_time_str}" if checkout_time_str else ""),
                    "checkin_time": checkin_time_str,
                    "checkout_time": checkout_time_str,
                    "expected_time": expected_time_str,
                    "late_by": "",
                })
            else:
                diff_sec = (checkin_dt - expected_start_dt).total_seconds()
                late_dur = _format_duration(diff_sec)
                result_employees.append({
                    **base_info,
                    "category": "Late In",
                    "status_badge": f"Late · {late_dur}",
                    "time_detail": f"In {checkin_time_str}" + (f" · Out {checkout_time_str}" if checkout_time_str else ""),
                    "checkin_time": checkin_time_str,
                    "checkout_time": checkout_time_str,
                    "expected_time": expected_time_str,
                    "late_by": late_dur,
                })
            continue

        # Case C: No check-in logged
        if _is_holiday_or_wo(emp):
            continue

        if is_today and target_date <= getdate(today()):
            result_employees.append({
                **base_info,
                "category": "Not Yet In",
                "status_badge": "Not Yet In",
                "time_detail": "No check-in yet",
                "checkin_time": "",
                "checkout_time": "",
                "expected_time": expected_time_str,
                "late_by": "",
            })
        elif not is_today and target_date < getdate(today()):
            result_employees.append({
                **base_info,
                "category": "Absent",
                "status_badge": "Absent",
                "time_detail": "No check-in recorded",
                "checkin_time": "",
                "checkout_time": "",
                "expected_time": expected_time_str,
                "late_by": "",
            })

    counts = {
        "not_yet_in": sum(1 for e in result_employees if e["category"] == "Not Yet In"),
        "late_in": sum(1 for e in result_employees if e["category"] == "Late In"),
        "on_time": sum(1 for e in result_employees if e["category"] == "On Time"),
        "on_leave_wfh": sum(1 for e in result_employees if e["category"] == "On Leave / WFH"),
        "absent": sum(1 for e in result_employees if e["category"] == "Absent"),
    }
    counts["total"] = len(result_employees)

    return {
        "is_manager": True,
        "date": str(target_date),
        "is_today": is_today,
        "direct_count": direct_count,
        "indirect_count": indirect_count,
        "counts": counts,
        "employees": result_employees,
    }


@frappe.whitelist()
def get_my_reporting_tree(date=None):
    """Return structured BFS reporting tree rooted at the logged-in manager with live status dots."""
    user = frappe.session.user
    if not user or user == "Guest":
        frappe.throw(_("Authentication required"), frappe.AuthenticationError)

    manager_emp = _get_manager_employee(user)
    if not manager_emp:
        return {"is_manager": False, "nodes": [], "direct_count": 0, "indirect_count": 0, "total_count": 0}

    hierarchy_nodes, direct_count, indirect_count = _get_downward_hierarchy(manager_emp.name)
    if not hierarchy_nodes:
        return {"is_manager": False, "nodes": [], "direct_count": 0, "indirect_count": 0, "total_count": 0}

    att_data = get_team_attendance_status(date=date)
    status_by_emp = {e["employee"]: e for e in att_data.get("employees", [])}

    children_map = {}
    for n in hierarchy_nodes:
        children_map.setdefault(n["reports_to"], []).append(n["employee"])

    sub_cache = {}

    def _count_total_subs(emp_id):
        if emp_id in sub_cache:
            return sub_cache[emp_id]
        kids = children_map.get(emp_id, [])
        total = len(kids)
        for k in kids:
            total += _count_total_subs(k)
        sub_cache[emp_id] = total
        return total

    enriched_nodes = []
    for n in hierarchy_nodes:
        emp_id = n["employee"]
        att_info = status_by_emp.get(emp_id)
        enriched_nodes.append({
            "employee": emp_id,
            "employee_name": n["employee_name"],
            "designation": n["designation"],
            "image": n["image"],
            "reports_to": n["reports_to"],
            "depth": n["depth"],
            "level": n["level"],
            "direct_reports_count": len(children_map.get(emp_id, [])),
            "total_subordinates_count": _count_total_subs(emp_id),
            "category": att_info["category"] if att_info else "WO / Holiday",
            "status_badge": att_info["status_badge"] if att_info else "WO / Holiday",
            "checkin_time": att_info.get("checkin_time", "") if att_info else "",
            "checkout_time": att_info.get("checkout_time", "") if att_info else "",
        })

    return {
        "is_manager": True,
        "manager": {
            "employee": manager_emp.name,
            "employee_name": manager_emp.employee_name,
        },
        "direct_count": direct_count,
        "indirect_count": indirect_count,
        "total_count": direct_count + indirect_count,
        "date": att_data.get("date"),
        "nodes": enriched_nodes,
    }


@frappe.whitelist()
def get_team_member_checkin_day(employee, date=None):
    """Fetch punches and non-LWP leave balances for an authorized downline employee (Direct or Indirect)."""
    user = frappe.session.user
    if not user or user == "Guest":
        frappe.throw(_("Authentication required"), frappe.AuthenticationError)

    if not employee or not frappe.db.exists("Employee", employee):
        frappe.throw(_("Invalid or missing Employee"), frappe.ValidationError)

    user_roles = frappe.get_roles(user)
    is_hr_or_admin = user == "Administrator" or "HR Manager" in user_roles or "HR User" in user_roles
    if not is_hr_or_admin:
        manager_emp = _get_manager_employee(user)
        downline = _get_downward_chain(manager_emp.name) if manager_emp else set()
        if employee not in downline:
            frappe.throw(_("You are not permitted to view this team member's attendance."), frappe.PermissionError)

    target_date = getdate(date) if date else getdate(today())
    data = _build_checkin_log_data(employee, target_date)
    data.pop("shift_info", None)
    data["date"] = str(target_date)

    # Compute leave balances using HRMS core helpers (avoiding validate_leave_access 403 for indirect reports)
    from hrms.hr.doctype.leave_application.leave_application import (
        get_leave_allocation_records,
        get_leave_balance_on,
        get_leaves_for_period,
        get_leaves_pending_approval_for_period,
    )

    lwp_types = set(frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name"))
    precision = cint(frappe.db.get_single_value("System Settings", "float_precision")) or 2
    alloc_records = get_leave_allocation_records(employee, target_date) or {}

    leave_balances = []
    prev_ignore_perms = getattr(frappe.flags, "ignore_permissions", False)
    frappe.flags.ignore_permissions = True
    try:
        for leave_type, alloc in alloc_records.items():
            if leave_type in lwp_types:
                continue
            rem = get_leave_balance_on(
                employee,
                leave_type,
                target_date,
                to_date=alloc.to_date,
                consider_all_leaves_in_the_allocation_period=True,
            )
            taken = get_leaves_for_period(employee, leave_type, alloc.from_date, alloc.to_date) * -1
            pending = get_leaves_pending_approval_for_period(employee, leave_type, alloc.from_date, alloc.to_date)
            leave_balances.append({
                "leave_type": leave_type,
                "total_allocated": flt(alloc.total_leaves_allocated, precision),
                "leaves_taken": flt(taken, precision),
                "leaves_pending_approval": flt(pending, precision),
                "remaining_leaves": flt(rem, precision),
            })
    finally:
        frappe.flags.ignore_permissions = prev_ignore_perms

    leave_balances.sort(key=lambda x: x["leave_type"])
    data["leave_balances"] = leave_balances
    emp_info = frappe.db.get_value("Employee", employee, ["employee_name", "designation"], as_dict=True)
    data["employee"] = employee
    data["employee_name"] = emp_info.employee_name if emp_info else employee
    data["designation"] = (emp_info.designation or "") if emp_info else ""
    return data
