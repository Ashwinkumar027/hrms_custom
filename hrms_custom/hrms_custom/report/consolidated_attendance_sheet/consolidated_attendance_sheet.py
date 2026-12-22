# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from calendar import monthrange
from datetime import datetime, timedelta
import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, today
from frappe.utils.nestedset import get_descendants_of
from hrms.utils import date_diff, get_date_range
from hrms.utils.holiday_list import (
    fill_employee_holiday_list_date_gaps_with_company_holiday_list,
    get_assigned_holiday_lists_to_employee_and_company,
)

KNOWN_LEAVE_CODES = {
    "casual leave": "CL",
    "comp-off": "CO",
    "compensatory off": "CO",
    "sick leave": "SL",
    "restricted holiday": "RH",
    "earned leave": "EL",
    "privilege leave": "EL",
    "probation casual leave": "PCL",
    "probation leave": "PCL",
    "paternity leave": "PL",
    "maternity leave": "ML",
    "loss of pay": "LOP",
    "leave without pay": "LWP",
    "leave with pay": "LWP",
}

REQUEST_REASON_MAP = {
    "regularization": "REG",
    "on duty": "OD",
    "work from home": "WFH",
    "week off credit": "WOC",
    "late in": "PER/LI",
    "early out": "PER/EO",
}


def execute(filters=None):
    filters = frappe._dict(filters or {})
    start_date, end_date = _resolve_date_range(filters)

    if start_date > end_date:
        frappe.throw(_("Start date cannot be greater than end date."))
    if date_diff(end_date, start_date) > 90:
        frappe.throw(_("Please set a date range less than 90 days."))

    companies = _resolve_companies(filters)
    if not companies:
        return [], [], None, None

    leave_catalog = _build_leave_type_catalog()
    employees, group_order = _get_report_employees(filters, companies, start_date, end_date)
    if not employees:
        return _build_columns(filters, start_date, end_date, leave_catalog), [], None, None

    columns = _build_columns(filters, start_date, end_date, leave_catalog)
    data, kpi_totals = _build_report_rows(
        filters=filters,
        employees=employees,
        group_order=group_order,
        start_date=start_date,
        end_date=end_date,
        leave_catalog=leave_catalog,
    )

    message = None
    if not filters.get("summarized_view"):
        kpi_html = _get_kpi_summary_html(kpi_totals)
        legend_html = _get_legend_message(leave_catalog)
        message = f"{kpi_html}{legend_html}"

    return columns, data, message, None


def _resolve_date_range(filters):
    if not filters.get("filter_based_on"):
        if filters.get("month") and filters.get("year"):
            filters.filter_based_on = "Month"
        else:
            filters.filter_based_on = "Date Range"

    if filters.filter_based_on == "Month":
        if not (filters.get("month") and filters.get("year")):
            frappe.throw(_("Please select month and year."))
        year = cint(filters.year)
        month = cint(filters.month)
        last_day = monthrange(year, month)[1]
        return getdate(f"{year}-{month:02d}-01"), getdate(f"{year}-{month:02d}-{last_day:02d}")

    if not (filters.get("start_date") and filters.get("end_date")):
        frappe.throw(_("Please set the date range."))
    return getdate(filters.start_date), getdate(filters.end_date)


def _resolve_companies(filters):
    if filters.get("company"):
        companies = [filters.company]
        if cint(filters.get("include_company_descendants", 1)):
            companies.extend(get_descendants_of("Company", filters.company) or [])
        return list(dict.fromkeys(companies))
    return frappe.get_all("Company", pluck="name")


def _auto_leave_code(name, used_codes):
    words = [w for w in "".join(ch if ch.isalnum() else " " for ch in name).split() if w]
    if not words:
        base = "L"
    elif len(words) == 1:
        base = words[0][:3].upper()
    else:
        base = "".join(w[0] for w in words[:4]).upper()

    candidate = base
    idx = 2
    while candidate in used_codes:
        candidate = f"{base[:3]}{idx}"
        idx += 1
    return candidate


def _build_leave_type_catalog():
    leave_types = frappe.get_all(
        "Leave Type",
        fields=["name", "is_lwp", "is_compensatory", "is_optional_leave", "include_holiday"],
        order_by="name asc",
    )
    catalog = {}
    used_codes = set()
    for lt in leave_types:
        low = (lt.name or "").strip().lower()
        code = KNOWN_LEAVE_CODES.get(low)
        if not code or code in used_codes:
            if code and code in used_codes and low in KNOWN_LEAVE_CODES:
                # Allow aliases like "Earned Leave" / "Privilege Leave" -> EL if only one is used
                pass
            else:
                code = _auto_leave_code(lt.name, used_codes)
        used_codes.add(code)
        catalog[low] = {
            "name": lt.name,
            "code": code,
            "is_lwp": bool(cint(lt.is_lwp)),
            "is_compensatory": bool(cint(lt.is_compensatory)),
            "is_optional_leave": bool(cint(lt.is_optional_leave)),
            "include_holiday": bool(cint(lt.include_holiday)),
        }
    return catalog


def _get_leave_code(leave_type_name, leave_catalog):
    low = (leave_type_name or "").strip().lower()
    if low in leave_catalog:
        return leave_catalog[low]["code"], leave_catalog[low]["is_lwp"]
    if low in KNOWN_LEAVE_CODES:
        return KNOWN_LEAVE_CODES[low], ("loss of pay" in low or "without pay" in low)
    return (leave_type_name or "L").strip().upper()[:6], False


def _get_report_employees(filters, companies, start_date, end_date):
    emp_filters = {"company": ["in", companies]}
    if filters.get("employee"):
        emp_filters["name"] = filters.employee
    if filters.get("department") and filters.department != "All Departments":
        emp_filters["department"] = filters.department
    if filters.get("branch"):
        emp_filters["branch"] = filters.branch

    permitted = frappe.get_list(
        "Employee",
        filters=emp_filters,
        fields=[
            "name",
            "employee_name",
            "status",
            "company",
            "department",
            "branch",
            "grade",
            "designation",
            "holiday_list",
            "date_of_joining",
            "relieving_date",
        ],
        order_by="name asc",
    )

    if filters.get("reports_to"):
        allowed = _get_downward_chain(filters.reports_to, include_left_since=start_date)
        permitted = [e for e in permitted if e.name in allowed]

    if not permitted:
        return [], []

    emp_ids = [e.name for e in permitted]
    emps_with_att = set(
        frappe.get_all(
            "Attendance",
            filters={
                "employee": ["in", emp_ids],
                "attendance_date": ["between", [start_date, end_date]],
                "docstatus": 1,
            },
            pluck="employee",
        )
    )

    filtered = []
    for e in permitted:
        doj = getdate(e.date_of_joining) if e.date_of_joining else None
        rel = getdate(e.relieving_date) if e.relieving_date else None
        if filters.get("employee") or e.name in emps_with_att:
            filtered.append(e)
        elif e.status == "Active" and (not doj or doj <= end_date):
            filtered.append(e)
        elif e.status == "Left" and rel and rel >= start_date and (not doj or doj <= end_date):
            filtered.append(e)

    group_by = (filters.get("group_by") or "").strip().lower()
    group_order = []
    if group_by:
        filtered.sort(key=lambda e: ((e.get(group_by) or ""), e.name))
        for val in [e.get(group_by) or "" for e in filtered]:
            if val and val not in group_order:
                group_order.append(val)
    return filtered, group_order


def _build_columns(filters, start_date, end_date, leave_catalog):
    columns = []
    group_by = filters.get("group_by")
    if group_by:
        options_mapping = {
            "Branch": "Branch",
            "Grade": "Employee Grade",
            "Department": "Department",
            "Designation": "Designation",
        }
        columns.append({
            "label": _(group_by),
            "fieldname": frappe.scrub(group_by),
            "fieldtype": "Link",
            "options": options_mapping.get(group_by),
            "width": 120,
        })

    columns.extend([
        {"label": _("Employee"), "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 140},
        {"label": _("Employee Name"), "fieldname": "employee_name", "fieldtype": "Data", "width": 150},
    ])

    if not filters.get("summarized_view"):
        columns.append({"label": _("Shift"), "fieldname": "shift", "fieldtype": "Data", "width": 125})
        day_abbr = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        for d_str in get_date_range(start_date, end_date):
            d_obj = getdate(d_str)
            columns.append({
                "label": f"{d_obj.day} {day_abbr[d_obj.weekday()]}",
                "fieldtype": "Data",
                "fieldname": d_obj.strftime("%d-%m-%Y"),
                "width": 86,
                "align": "center",
            })

    columns.extend([
        {"label": _("Present"), "fieldname": "total_present", "fieldtype": "Float", "width": 85},
        {"label": _("Paid Leave"), "fieldname": "total_paid_leave", "fieldtype": "Float", "width": 95},
        {"label": _("WO / Holidays"), "fieldname": "total_wo_holidays", "fieldtype": "Float", "width": 105},
        {"label": _("Grace Used"), "fieldname": "total_grace_used", "fieldtype": "Int", "width": 95},
        {"label": _("LOP / Absent"), "fieldname": "total_lop_absent", "fieldtype": "Float", "width": 105},
        {"label": _("Unmarked"), "fieldname": "total_unmarked", "fieldtype": "Float", "width": 90},
        {"label": _("Payable Days"), "fieldname": "payable_days", "fieldtype": "Float", "width": 105},
    ])

    if filters.get("summarized_view"):
        for info in leave_catalog.values():
            columns.append({
                "label": info["name"],
                "fieldname": frappe.scrub(info["name"]),
                "fieldtype": "Float",
                "width": 115,
            })
        columns.extend([
            {"label": _("Total Late Entries"), "fieldname": "total_late_entries", "fieldtype": "Int", "width": 125},
            {"label": _("Total Early Exits"), "fieldname": "total_early_exits", "fieldtype": "Int", "width": 125},
        ])

    return columns


def _get_holiday_maps(employees, start_date, end_date):
    emp_details = {e.name: e for e in employees}
    emp_ids = list(emp_details.keys())
    companies = list({e.company for e in employees if e.company})

    assigned_lists = get_assigned_holiday_lists_to_employee_and_company(
        emp_ids + companies, start_date, end_date
    )

    company_default_hl = {}
    if companies:
        for c in frappe.get_all("Company", filters={"name": ["in", companies]}, fields=["name", "default_holiday_list"]):
            if c.default_holiday_list:
                company_default_hl[c.name] = c.default_holiday_list

    shift_assignments = frappe.get_all(
        "Shift Assignment",
        filters={
            "employee": ["in", emp_ids],
            "docstatus": 1,
            "start_date": ["<=", end_date],
        },
        fields=["employee", "shift_type", "start_date", "end_date"],
        order_by="start_date desc",
    )
    shift_names = list({sa.shift_type for sa in shift_assignments if sa.shift_type})
    shift_hl_map = {}
    if shift_names:
        for st in frappe.get_all("Shift Type", filters={"name": ["in", shift_names]}, fields=["name", "holiday_list"]):
            if st.holiday_list:
                shift_hl_map[st.name] = st.holiday_list

    sa_by_emp = {}
    for sa in shift_assignments:
        sa_by_emp.setdefault(sa.employee, []).append(sa)

    emp_hl_ranges = {}
    used_hl_names = set(shift_hl_map.values())
    for emp_id, emp_doc in emp_details.items():
        emp_ranges = assigned_lists.get(emp_id, [])
        comp_ranges = assigned_lists.get(emp_doc.company, [])
        ranges = fill_employee_holiday_list_date_gaps_with_company_holiday_list(
            emp_ranges, comp_ranges, start_date, end_date
        )
        if not ranges:
            fallback_hl = emp_doc.holiday_list or company_default_hl.get(emp_doc.company)
            if fallback_hl:
                ranges = [{"holiday_list": fallback_hl, "from_date": start_date, "to_date": end_date}]
        emp_hl_ranges[emp_id] = ranges
        for r in ranges:
            used_hl_names.add(r["holiday_list"])

    hl_day_map = {}
    if used_hl_names:
        rows = frappe.get_all(
            "Holiday",
            filters={
                "parent": ["in", list(used_hl_names)],
                "holiday_date": ["between", [start_date, end_date]],
            },
            fields=["parent", "holiday_date", "weekly_off"],
        )
        for h in rows:
            hl_day_map[(h.parent, getdate(h.holiday_date))] = "WO" if cint(h.weekly_off) else "H"

    def resolve_holiday(emp_id, d_obj):
        # 1. Shift-specific holiday list on active Shift Assignment
        for sa in sa_by_emp.get(emp_id, []):
            sd = getdate(sa.start_date)
            ed = getdate(sa.end_date) if sa.end_date else None
            if sd <= d_obj and (not ed or d_obj <= ed):
                st_hl = shift_hl_map.get(sa.shift_type)
                if st_hl and "optional" not in st_hl.lower():
                    return hl_day_map.get((st_hl, d_obj), "")
                break
        # 2. Employee -> Company HLA / default holiday list
        for r in emp_hl_ranges.get(emp_id, []):
            hl = r["holiday_list"]
            if "optional" in (hl or "").lower():
                continue
            if getdate(r["from_date"]) <= d_obj <= getdate(r["to_date"]):
                return hl_day_map.get((hl, d_obj), "")
        return ""

    return resolve_holiday, sa_by_emp


def _build_report_rows(filters, employees, group_order, start_date, end_date, leave_catalog):
    emp_ids = [e.name for e in employees]
    date_list = [getdate(d) for d in get_date_range(start_date, end_date)]
    today_date = getdate(today())
    resolve_holiday, sa_by_emp = _get_holiday_maps(employees, start_date, end_date)

    # 1. Submitted Attendance
    att_records = frappe.get_all(
        "Attendance",
        filters={
            "employee": ["in", emp_ids],
            "attendance_date": ["between", [start_date, end_date]],
            "docstatus": 1,
        },
        fields=[
            "name",
            "employee",
            "attendance_date",
            "shift",
            "status",
            "leave_type",
            "leave_application",
            "half_day_status",
            "late_entry",
            "early_exit",
            "custom_permission_type",
            "custom_permission_regularized",
            "custom_absent_due_to_missing_checkout",
            "custom_late_grace_used",
            "custom_late_lop_applied",
            "custom_attendance_request",
            "attendance_request",
            "working_hours",
        ],
    )

    att_names = [a.name for a in att_records]
    auto_closed_att_names = set()
    if att_names:
        auto_closed_att_names = set(
            frappe.get_all(
                "Employee Checkin",
                filters={"attendance": ["in", att_names], "log_type": "OUT", "custom_auto_closed": 1},
                pluck="attendance",
            )
        )

    att_by_emp_date = {}
    shifts_by_emp = {}
    late_exits_by_emp = {}
    for att in att_records:
        d_obj = getdate(att.attendance_date)
        att_by_emp_date[(att.employee, d_obj)] = att
        if att.shift:
            shifts_by_emp.setdefault(att.employee, set()).add(att.shift)
        if d_obj <= today_date:
            le = late_exits_by_emp.setdefault(att.employee, {"late": 0, "early": 0})
            if cint(att.late_entry):
                le["late"] += 1
            if cint(att.early_exit):
                le["early"] += 1

    # 2. Leave Applications (Approved & Active Pending; ignore Rejected/Cancelled)
    leave_apps = frappe.get_all(
        "Leave Application",
        filters={
            "employee": ["in", emp_ids],
            "docstatus": ["in", [0, 1]],
            "status": ["in", ["Open", "Applied", "Approved"]],
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date],
        },
        fields=["name", "employee", "leave_type", "from_date", "to_date", "half_day", "half_day_date", "docstatus"],
    )
    pending_leaves = {}
    for la in leave_apps:
        if la.docstatus != 0:
            continue
        l_code, _ = _get_leave_code(la.leave_type, leave_catalog)
        include_hol = leave_catalog.get((la.leave_type or "").strip().lower(), {}).get("include_holiday", False)
        curr = max(getdate(la.from_date), start_date)
        last = min(getdate(la.to_date), end_date)
        while curr <= last:
            is_half = bool(la.half_day and (not la.half_day_date or getdate(la.half_day_date) == curr))
            code = f"HD/{l_code}-PND" if is_half else f"{l_code}-PND"
            pending_leaves[(la.employee, curr)] = {
                "code": code,
                "doc_key": ("Leave Application", la.name),
                "include_holiday": include_hol,
            }
            curr += timedelta(days=1)

    # 3. Attendance Requests (Approved + Active Pending ONLY — exclude Rejected & Cancelled)
    ar_fields = [
        "name",
        "employee",
        "reason",
        "from_date",
        "to_date",
        "half_day",
        "half_day_date",
        "include_holidays",
        "docstatus",
        "workflow_state",
    ]
    att_requests = frappe.get_all(
        "Attendance Request",
        filters={
            "employee": ["in", emp_ids],
            "docstatus": ["in", [0, 1]],
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date],
        },
        fields=ar_fields,
    )
    ar_by_name = {ar.name: ar for ar in att_requests}
    pending_requests = {}
    approved_requests = {}
    for ar in att_requests:
        wf_state = (ar.workflow_state or "").strip()
        if ar.docstatus == 0 and wf_state in ("Rejected", "Cancelled", "Draft"):
            continue
        r_reason = (ar.reason or "").strip().lower()
        r_code = REQUEST_REASON_MAP.get(r_reason, (ar.reason or "").strip().upper())
        if not r_code:
            continue
        include_hol = bool(cint(ar.include_holidays)) or r_reason == "week off credit"
        curr = max(getdate(ar.from_date), start_date)
        last = min(getdate(ar.to_date), end_date)
        while curr <= last:
            is_half = bool(cint(ar.half_day) and (not ar.half_day_date or getdate(ar.half_day_date) == curr))
            if ar.docstatus == 0:
                p_code = f"HD/{r_code}-PND" if (is_half and r_code in ("REG", "OD")) else f"{r_code}-PND"
                pending_requests[(ar.employee, curr)] = {
                    "code": p_code,
                    "doc_key": ("Attendance Request", ar.name),
                    "include_holiday": include_hol,
                }
            elif ar.docstatus == 1:
                approved_requests[(ar.employee, curr)] = {
                    "code": r_code,
                    "is_half": is_half,
                    "name": ar.name,
                }
            curr += timedelta(days=1)

    # 4. Compensatory Leave Requests (Approved & Pending)
    clr_meta = frappe.get_meta("Compensatory Leave Request")
    clr_fields = ["name", "employee", "work_from_date", "work_end_date", "half_day", "half_day_date", "docstatus"]
    if clr_meta.has_field("custom_status"):
        clr_fields.append("custom_status")
    comp_requests = frappe.get_all(
        "Compensatory Leave Request",
        filters={
            "employee": ["in", emp_ids],
            "docstatus": ["in", [0, 1]],
            "work_from_date": ["<=", end_date],
            "work_end_date": [">=", start_date],
        },
        fields=clr_fields,
    )
    pending_comp_off = {}
    approved_comp_off = {}
    for clr in comp_requests:
        if clr.docstatus == 0 and (clr.get("custom_status") or "") in ("Rejected", "Cancelled"):
            continue
        curr = max(getdate(clr.work_from_date), start_date)
        last = min(getdate(clr.work_end_date), end_date)
        while curr <= last:
            is_half = bool(cint(clr.half_day) and (not clr.half_day_date or getdate(clr.half_day_date) == curr))
            if clr.docstatus == 0:
                pending_comp_off[(clr.employee, curr)] = {
                    "code": "HD/WOC-PND" if is_half else "WOC-PND",
                    "doc_key": ("Compensatory Leave Request", clr.name),
                    "include_holiday": True,
                }
            elif clr.docstatus == 1:
                approved_comp_off[(clr.employee, curr)] = {
                    "code": "HD/WOC" if is_half else "WOC",
                    "is_half": is_half,
                }
            curr += timedelta(days=1)

    # Fetch any linked Attendance Requests outside date filter (just in case)
    missing_ar_names = {
        (att.custom_attendance_request or att.attendance_request)
        for att in att_records
        if (att.custom_attendance_request or att.attendance_request)
        and (att.custom_attendance_request or att.attendance_request) not in ar_by_name
    }
    if missing_ar_names:
        for ar in frappe.get_all(
            "Attendance Request",
            filters={"name": ["in", list(missing_ar_names)]},
            fields=ar_fields,
        ):
            ar_by_name[ar.name] = ar

    data = []
    group_by = (filters.get("group_by") or "").strip().lower()
    current_group = None

    active_headcount = 0
    leaver_headcount = 0
    total_present_kpi = 0.0
    total_lop_kpi = 0.0
    pending_doc_keys = set()
    pending_day_cells = 0

    for emp_doc in employees:
        if group_by:
            g_val = emp_doc.get(group_by) or ""
            if g_val and g_val != current_group:
                current_group = g_val
                data.append({group_by: g_val})

        if emp_doc.status == "Active":
            active_headcount += 1
        elif emp_doc.status == "Left":
            leaver_headcount += 1

        emp_shifts = sorted(shifts_by_emp.get(emp_doc.name, set()))
        if not emp_shifts:
            emp_shifts = sorted({sa.shift_type for sa in sa_by_emp.get(emp_doc.name, []) if sa.shift_type})
        shift_label = ", ".join(emp_shifts)

        row = {
            "employee": emp_doc.name,
            "employee_name": emp_doc.employee_name,
            "shift": shift_label,
        }

        doj = getdate(emp_doc.date_of_joining) if emp_doc.date_of_joining else None
        rel = getdate(emp_doc.relieving_date) if emp_doc.relieving_date else None

        emp_present = 0.0
        emp_paid_leave = 0.0
        emp_wo_hol = 0.0
        emp_grace = 0
        emp_lop = 0.0
        emp_unmarked = 0.0
        eligible_days = 0
        leave_type_counts = {frappe.scrub(info["name"]): 0.0 for info in leave_catalog.values()}

        for d_obj in date_list:
            att = att_by_emp_date.get((emp_doc.name, d_obj))
            in_employment = (not doj or d_obj >= doj) and (not rel or d_obj <= rel)
            if in_employment and d_obj <= today_date:
                eligible_days += 1

            hol_code = resolve_holiday(emp_doc.name, d_obj) if in_employment else ""
            outcome = _evaluate_day(
                emp=emp_doc.name,
                d_obj=d_obj,
                in_employment=in_employment,
                today_date=today_date,
                hol_code=hol_code,
                att=att,
                auto_closed_att_names=auto_closed_att_names,
                pending_leaves=pending_leaves,
                pending_requests=pending_requests,
                pending_comp_off=pending_comp_off,
                approved_requests=approved_requests,
                approved_comp_off=approved_comp_off,
                ar_by_name=ar_by_name,
                leave_catalog=leave_catalog,
            )

            if not filters.get("summarized_view"):
                row[d_obj.strftime("%d-%m-%Y")] = outcome["code"]

            if in_employment and d_obj <= today_date:
                emp_present += outcome["present"]
                emp_paid_leave += outcome["paid_leave"]
                emp_wo_hol += outcome["wo_holiday"]
                emp_grace += outcome["grace_used"]
                emp_lop += outcome["lop_absent"]
                emp_unmarked += outcome["unmarked"]

                if outcome.get("leave_type_scrub"):
                    k = outcome["leave_type_scrub"]
                    leave_type_counts[k] = leave_type_counts.get(k, 0.0) + outcome["leave_type_days"]

            if outcome.get("pending_doc_key"):
                pending_doc_keys.add(outcome["pending_doc_key"])
                pending_day_cells += 1

        payable_days = max(0.0, eligible_days - emp_lop - emp_unmarked)

        row["total_present"] = round(emp_present, 2)
        row["total_paid_leave"] = round(emp_paid_leave, 2)
        row["total_wo_holidays"] = round(emp_wo_hol, 2)
        row["total_grace_used"] = emp_grace
        row["total_lop_absent"] = round(emp_lop, 2)
        row["total_unmarked"] = round(emp_unmarked, 2)
        row["payable_days"] = round(payable_days, 2)

        if filters.get("summarized_view"):
            row.update(leave_type_counts)
            le = late_exits_by_emp.get(emp_doc.name, {"late": 0, "early": 0})
            row["total_late_entries"] = le["late"]
            row["total_early_exits"] = le["early"]

        total_present_kpi += emp_present
        total_lop_kpi += emp_lop
        data.append(row)

    kpi_totals = {
        "active_headcount": active_headcount,
        "leaver_headcount": leaver_headcount,
        "present_days": total_present_kpi,
        "lop_absent_days": total_lop_kpi,
        "pending_requests": len(pending_doc_keys),
        "pending_days": pending_day_cells,
    }
    return data, kpi_totals


def _evaluate_day(
    emp,
    d_obj,
    in_employment,
    today_date,
    hol_code,
    att,
    auto_closed_att_names,
    pending_leaves,
    pending_requests,
    pending_comp_off,
    approved_requests,
    approved_comp_off,
    ar_by_name,
    leave_catalog,
):
    if not in_employment and not att:
        return {
            "code": "",
            "present": 0.0,
            "paid_leave": 0.0,
            "lop_absent": 0.0,
            "wo_holiday": 0.0,
            "unmarked": 0.0,
            "grace_used": 0,
        }

    # Base numerical & status evaluation from submitted Attendance / Holidays / Unmarked
    present = 0.0
    paid_leave = 0.0
    lop_absent = 0.0
    wo_holiday = 0.0
    unmarked = 0.0
    grace_used = 0
    leave_type_scrub = None
    leave_type_days = 0.0
    code = ""

    is_missing_co = bool(att and cint(att.custom_absent_due_to_missing_checkout) == 1)

    if att:
        req_name = att.custom_attendance_request or att.attendance_request
        linked_ar = ar_by_name.get(req_name) if req_name else None
        req_reason_str = (linked_ar.reason if linked_ar else "") or ""
        req_code = REQUEST_REASON_MAP.get(req_reason_str.strip().lower(), "")
        if not req_code and (emp, d_obj) in approved_requests:
            req_code = approved_requests[(emp, d_obj)]["code"]

        if att.status == "On Leave":
            l_code, is_lwp = _get_leave_code(att.leave_type, leave_catalog)
            code = l_code
            leave_type_scrub = frappe.scrub(att.leave_type) if att.leave_type else None
            leave_type_days = 1.0
            if is_lwp:
                lop_absent = 1.0
            else:
                paid_leave = 1.0

        elif att.status == "Half Day":
            if is_missing_co and not (req_code in ("REG", "OD") and not att.leave_application):
                code = "M(CO)"
                present = 0.5
                lop_absent = 0.5
            elif cint(att.custom_late_lop_applied) == 1:
                code = "HD/LOP"
                present = 0.5
                lop_absent = 0.5
            elif req_code in ("REG", "OD") and not att.leave_application:
                code = f"HD/{req_code}"
                present = 0.5
                lop_absent = 0.5
            elif att.leave_type:
                l_code, is_lwp = _get_leave_code(att.leave_type, leave_catalog)
                leave_type_scrub = frappe.scrub(att.leave_type)
                if is_lwp:
                    if att.leave_application and att.half_day_status == "Absent":
                        code = l_code
                        lop_absent = 1.0
                        leave_type_days = 0.5
                    else:
                        code = "HD/LOP"
                        present = 0.5
                        lop_absent = 0.5
                        leave_type_days = 0.5
                else:
                    leave_type_days = 0.5
                    has_half_req = req_code in ("REG", "OD")
                    if att.half_day_status == "Absent" and not has_half_req:
                        code = f"HD/{l_code}+A"
                        paid_leave = 0.5
                        lop_absent = 0.5
                    else:
                        code = f"HD/{l_code}"
                        present = 0.5
                        paid_leave = 0.5
            else:
                half_present = att.half_day_status == "Present" or flt(att.working_hours) > 0
                code = "HD/LOP" if half_present else "A"
                present = 0.5 if half_present else 0.0
                lop_absent = 0.5 if half_present else 1.0

        elif att.status == "Absent":
            code = "M(CO)" if is_missing_co else "A"
            lop_absent = 1.0

        elif att.status in ("Present", "Work From Home"):
            if is_missing_co and hol_code and req_code not in ("REG", "OD", "WFH", "WOC"):
                code = "M(CO)"
                present = 0.0
                lop_absent = 0.5
                wo_holiday = 0.5
            else:
                present = 1.0
                grace_used = 1 if cint(att.custom_late_grace_used) == 1 else 0
                g_suffix = "(G)" if grace_used else ""

                if (emp, d_obj) in approved_comp_off:
                    code = f"WOC{g_suffix}"
                elif req_code in ("REG", "OD", "WFH", "WOC"):
                    code = f"{req_code}{g_suffix}"
                elif cint(att.custom_permission_regularized) == 1:
                    p_type = (att.custom_permission_type or "").strip().lower()
                    if p_type == "late in":
                        code = f"PER/LI{g_suffix}"
                    elif p_type == "early out":
                        code = f"PER/EO{g_suffix}"
                    else:
                        code = f"P{g_suffix}"
                elif att.status == "Work From Home":
                    code = f"WFH{g_suffix}"
                else:
                    code = f"P{g_suffix}"

    else:
        if hol_code:
            code = hol_code
            wo_holiday = 1.0
        elif in_employment and d_obj <= today_date:
            code = "UM"
            unmarked = 1.0
        else:
            code = ""

    # Display-only pending overlay (never overwrites WO/H unless include_holiday is set)
    pending_doc_key = None
    p_entry = (
        pending_leaves.get((emp, d_obj))
        or pending_requests.get((emp, d_obj))
        or pending_comp_off.get((emp, d_obj))
    )
    if p_entry:
        if not hol_code or p_entry.get("include_holiday"):
            code = p_entry["code"]
            pending_doc_key = p_entry["doc_key"]

    return {
        "code": code,
        "present": present,
        "paid_leave": paid_leave,
        "lop_absent": lop_absent,
        "wo_holiday": wo_holiday,
        "unmarked": unmarked,
        "grace_used": grace_used,
        "leave_type_scrub": leave_type_scrub,
        "leave_type_days": leave_type_days,
        "pending_doc_key": pending_doc_key,
    }


def _get_kpi_summary_html(kpi):
    present_days = flt(kpi.get("present_days"))
    lop_days = flt(kpi.get("lop_absent_days"))
    denom = present_days + lop_days
    att_rate = (present_days / denom * 100.0) if denom > 0 else 0.0

    leaver_note = (
        f" <span style='font-size: 11px; color: #64748b;'>(+{kpi['leaver_headcount']} Left)</span>"
        if kpi.get("leaver_headcount")
        else ""
    )

    return f"""
    <div style="display: flex; gap: 14px; margin-bottom: 12px; flex-wrap: wrap; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">
        <div style="flex: 1; min-width: 170px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); border-left: 4px solid #3b82f6;">
            <div style="font-size: 11px; font-weight: 600; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;">Active Headcount</div>
            <div style="font-size: 22px; font-weight: 700; color: #1e293b; margin-top: 2px;">{kpi.get('active_headcount', 0)} <span style="font-size: 12px; font-weight: 500; color: #94a3b8;">Employees</span>{leaver_note}</div>
        </div>
        <div style="flex: 1; min-width: 170px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); border-left: 4px solid #10b981;">
            <div style="font-size: 11px; font-weight: 600; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;">Attendance Rate</div>
            <div style="font-size: 22px; font-weight: 700; color: #0f766e; margin-top: 2px;">{att_rate:.1f}%</div>
        </div>
        <div style="flex: 1; min-width: 170px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); border-left: 4px solid #e74c3c;">
            <div style="font-size: 11px; font-weight: 600; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;">Absences / LOP / M(CO)</div>
            <div style="font-size: 22px; font-weight: 700; color: #e74c3c; margin-top: 2px;">{lop_days:g} <span style="font-size: 12px; font-weight: 500; color: #94a3b8;">Days</span></div>
        </div>
        <div style="flex: 1; min-width: 170px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); border-left: 4px solid #f59e0b;">
            <div style="font-size: 11px; font-weight: 600; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;">Pending Approvals</div>
            <div style="font-size: 22px; font-weight: 700; color: #b45309; margin-top: 2px;">{kpi.get('pending_requests', 0)} <span style="font-size: 12px; font-weight: 500; color: #94a3b8;">Requests ({kpi.get('pending_days', 0)} Days)</span></div>
        </div>
    </div>
    """


def _get_legend_message(leave_catalog):
    paid_style = "color: #1d4ed8; background: #eff6ff; border: 1px solid #bfdbfe; padding: 2px 5px; border-radius: 4px; font-weight: 600;"
    lwp_style = "color: #ffffff; background: #e74c3c; border: 1px solid #c0392b; padding: 2px 5px; border-radius: 4px; font-weight: 700;"
    hd_lop_style = "color: #b91c1c; background: #fef2f2; border: 1px solid #fca5a5; padding: 2px 5px; border-radius: 4px; font-weight: 700;"

    paid_items = []
    lwp_items = []
    seen_codes = set()
    for info in leave_catalog.values():
        if (info.get("name") or "").strip().startswith("_Test"):
            continue
        key = (info["code"], info["is_lwp"])
        if key in seen_codes:
            continue
        seen_codes.add(key)
        if info["is_lwp"]:
            lwp_items.append((f"{info['name']} (1.0)", info["code"], lwp_style))
        else:
            paid_items.append((info["name"], info["code"], paid_style))

    paid_items.append(("Half-Day Paid Leave (0 LOP)", "HD/CL", "color: #7c3aed; background: #faf5ff; border: 1px solid #f3e8ff; padding: 2px 5px; border-radius: 4px; font-weight: 600;"))

    deduction_items = [
        ("Absent (1.0)", "A", "color: #dc2626; font-weight: 800;"),
        *lwp_items,
        ("Half-Day LOP (0.5)", "HD/LOP", hd_lop_style),
        ("Missing Checkout (0.5 / 1.0 LOP)", "M(CO)", lwp_style),
        ("Half-Day Leave + Absent (0.5)", "HD/CL+A", hd_lop_style),
        ("Unmarked Past Day", "UM", "color: #475569; background: #f1f5f9; border: 1px solid #cbd5e1; padding: 2px 5px; border-radius: 4px; font-weight: 600;"),
    ]

    sections = [
        (
            "Attendance (Paid)",
            [
                ("Present", "P", "color: #15803d; font-weight: 700;"),
                ("Present (Grace Used)", "P(G)", "color: #0891b2; background: #ecfeff; border: 1px solid #a5f3fc; padding: 2px 5px; border-radius: 4px; font-weight: 700;"),
                ("Work From Home", "WFH", "color: #15803d; font-weight: 700;"),
                ("Weekly Off", "WO", "color: #94a3b8; font-weight: 600;"),
                ("Holiday", "H", "color: #94a3b8; font-weight: 600;"),
            ],
        ),
        ("Deductions & Unmarked", deduction_items),
        ("Approved Paid Leaves", paid_items),
        (
            "Requests & Permissions",
            [
                ("Regularization", "REG", "color: #0f766e; background: #f0fdfa; border: 1px solid #99f6e4; padding: 2px 5px; border-radius: 4px; font-weight: 600;"),
                ("Half-Day Reg (0.5)", "HD/REG", hd_lop_style),
                ("On Duty", "OD", "color: #0f766e; background: #f0fdfa; border: 1px solid #99f6e4; padding: 2px 5px; border-radius: 4px; font-weight: 600;"),
                ("Half-Day OD (0.5)", "HD/OD", hd_lop_style),
                ("Week Off / Comp-Off Credit", "WOC", "color: #0f766e; background: #f0fdfa; border: 1px solid #99f6e4; padding: 2px 5px; border-radius: 4px; font-weight: 600;"),
                ("Late In Permission", "PER/LI", "color: #6d28d9; background: #f5f3ff; border: 1px solid #ddd6fe; padding: 2px 5px; border-radius: 4px; font-weight: 600;"),
                ("Early Out Permission", "PER/EO", "color: #6d28d9; background: #f5f3ff; border: 1px solid #ddd6fe; padding: 2px 5px; border-radius: 4px; font-weight: 600;"),
            ],
        ),
        (
            "Pending Approvals",
            [
                ("Active Pending Requests (excludes Rejected/Cancelled)", "*-PND (e.g. CL-PND, REG-PND, OD-PND, WOC-PND)", "color: #e74c3c; background: #fff5f5; border: 1px dashed #e74c3c; padding: 2px 5px; border-radius: 4px; font-weight: 700;"),
            ],
        ),
    ]

    import json
    lwp_codes_json = frappe.utils.escape_html(
        json.dumps(sorted({info["code"] for info in leave_catalog.values() if info.get("is_lwp") and info.get("code")}))
    )
    details_html = f"""
    <span id="cas-lwp-codes" data-lwp-codes="{lwp_codes_json}" style="display:none;"></span>
    <details style="margin-bottom: 12px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px 14px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-size: 11.5px;">
        <summary style="font-weight: 600; color: #475569; cursor: pointer; user-select: none; outline: none; padding: 2px 0;">
            Attendance Legend & Leave Codes
            <span style="font-weight: 400; color: #94a3b8; font-size: 11px; margin-left: 8px;">(Click to expand / collapse)</span>
        </summary>
        <div style="margin-top: 10px; display: flex; flex-direction: column; gap: 8px;">
    """

    for title, items in sections:
        details_html += f"""
            <div style="display: flex; align-items: baseline; flex-wrap: wrap; gap: 6px;">
                <span style="font-weight: 600; color: #334155; min-width: 165px;">{title}:</span>
        """
        for label, code, style_str in items:
            safe_label = frappe.utils.escape_html(str(label))
            safe_code = frappe.utils.escape_html(str(code))
            details_html += f"""
                <span style="display: inline-flex; align-items: center; gap: 4px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 4px; padding: 2px 6px; margin: 1px 2px;">
                    <span style="color: #64748b; font-size: 11px;">{safe_label}</span>
                    <span style="{style_str} font-size: 10.5px;">{safe_code}</span>
                </span>
            """
        details_html += "</div>"

    details_html += """
        </div>
    </details>
    """
    return details_html


def _get_downward_chain(manager, include_left_since=None):
    """BFS through Employee.reports_to to find all employees under `manager`."""
    result = set()
    frontier = [manager]

    while frontier:
        emp_filters = {"reports_to": ["in", frontier]}
        if not include_left_since:
            emp_filters["status"] = "Active"
        rows = frappe.get_all(
            "Employee",
            filters=emp_filters,
            fields=["name", "status", "relieving_date"],
        )
        new_children = []
        for r in rows:
            if r.name in result:
                continue
            if include_left_since and r.status == "Left":
                if not r.relieving_date or getdate(r.relieving_date) < getdate(include_left_since):
                    continue
            new_children.append(r.name)
        result.update(new_children)
        frontier = new_children

    return result
