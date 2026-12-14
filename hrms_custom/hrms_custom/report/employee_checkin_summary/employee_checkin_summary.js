frappe.query_reports["Employee Checkin Summary"] = {
    filters: [
        {
            fieldname: "start_date",
            label: __("Start Date"),
            fieldtype: "Date",
            default: get_payroll_period_start(),
            reqd: 1,
        },
        {
            fieldname: "end_date",
            label: __("End Date"),
            fieldtype: "Date",
            default: get_payroll_period_end(),
            reqd: 1,
        },
        {
            fieldname: "status",
            label: __("Status"),
            fieldtype: "Select",
            options: ["", "Completed", "Missing Check-out", "Missing Check-in", "Auto Closed", "Unregularized Anomalies", "Not Checked In"],
        },
        {
            fieldname: "employee",
            label: __("Employee"),
            fieldtype: "Link",
            options: "Employee",
        },
        {
            fieldname: "company",
            label: __("Company"),
            fieldtype: "Link",
            options: "Company",
        },
        {
            fieldname: "reports_to",
            label: __("Reports To"),
            fieldtype: "Link",
            options: "Employee",
            description: __("Shows this employee's full reporting chain, including indirect reports"),
        },
        {
            fieldname: "department",
            label: __("Department"),
            fieldtype: "Link",
            options: "Department",
        },
        {
            fieldname: "branch",
            label: __("Branch"),
            fieldtype: "Link",
            options: "Branch",
        },
    ],
    formatter: function (value, row, column, data, default_formatter) {
        value = default_formatter(value, row, column, data);

        if (!data) return value;

        // 1. Missing Check In
        if (column.fieldname === "check_in" && !data.check_in) {
            value = "<span style='background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; padding: 2px 6px; border-radius: 4px; font-weight: 700; font-size: 10.5px;'>MISSING</span>";
        }

        // 2. Missing Check Out
        if (column.fieldname === "check_out") {
            if (!data.check_out) {
                value = "<span style='background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; padding: 2px 6px; border-radius: 4px; font-weight: 700; font-size: 10.5px;'>MISSING</span>";
            } else if (data.auto_closed === "AUTO") {
                value = "<span style='color: #ea580c; font-weight: 600;'>" + value + "</span>";
            }
        }

        // 3. Checkout Type / Auto Closed Badge
        if (column.fieldname === "auto_closed") {
            if (data.auto_closed === "AUTO") {
                value = "<span style='background: #fff7ed; color: #ea580c; border: 1px solid #ffedd5; padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>Auto Closed</span>";
            } else if (data.status === "Completed" || (data.status === "Missing Check-in" && data.check_out)) {
                value = "<span style='background: #f0fdf4; color: #16a34a; border: 1px solid #dcfce7; padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>Regular</span>";
            } else if (data.status === "Missing Check-out") {
                value = "<span style='background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; padding: 2px 7px; border-radius: 4px; font-weight: 700; font-size: 10.5px;'>Missing Out</span>";
            } else {
                value = "<span style='color: #94a3b8;'>-</span>";
            }
        }

        // 3b. Arrival Status Badge
        if (column.fieldname === "arrival_status" && data.arrival_status) {
            if (data.arrival_status === "Late LOP") {
                value = "<span style='background: #fef2f2; color: #b91c1c; border: 1px solid #fca5a5; padding: 2px 7px; border-radius: 4px; font-weight: 700; font-size: 10.5px;'>Late LOP</span>";
            } else if (data.arrival_status === "Missing In") {
                value = "<span style='background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; padding: 2px 7px; border-radius: 4px; font-weight: 700; font-size: 10.5px;'>Missing In</span>";
            } else if (data.arrival_status === "Grace Used") {
                value = "<span style='background: #ecfeff; color: #0891b2; border: 1px solid #a5f3fc; padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>Grace</span>";
            } else if (data.arrival_status === "Regularized") {
                value = "<span style='background: #f0fdfa; color: #0f766e; border: 1px solid #99f6e4; padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>Regularized</span>";
            } else {
                value = "<span style='background: #f8fafc; color: #475569; border: 1px solid #e2e8f0; padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>On Time</span>";
            }
        }

        // 3c. Attendance Status Badge
        if (column.fieldname === "attendance_status" && data.attendance_status) {
            const st = String(data.attendance_status).trim();
            if (st === "Absent" || st === "Leave Without Pay" || st.startsWith("Missing Out")) {
                value = "<span style='background: #e74c3c; color: #ffffff; padding: 2px 7px; border-radius: 4px; font-weight: 700; font-size: 10.5px;'>" + frappe.utils.escape_html(st) + "</span>";
            } else if (st.includes("(Pending)")) {
                value = "<span style='background: #fff5f5; color: #e74c3c; border: 1px dashed #e74c3c; padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>" + frappe.utils.escape_html(st) + "</span>";
            } else if (st.startsWith("Half-Day")) {
                value = "<span style='background: #fef2f2; color: #b91c1c; border: 1px solid #fca5a5; padding: 2px 7px; border-radius: 4px; font-weight: 700; font-size: 10.5px;'>" + frappe.utils.escape_html(st) + "</span>";
            } else if (st === "Present" || st === "Present (Grace)" || st === "Work From Home") {
                value = "<span style='background: #f0fdf4; color: #15803d; border: 1px solid #bbf7d0; padding: 2px 7px; border-radius: 4px; font-weight: 700; font-size: 10.5px;'>" + frappe.utils.escape_html(st) + "</span>";
            } else if (st === "Regularized" || st === "On Duty" || st.includes("(Approved)")) {
                value = "<span style='background: #f0fdfa; color: #0f766e; border: 1px solid #99f6e4; padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>" + frappe.utils.escape_html(st) + "</span>";
            } else if (st === "Unmarked") {
                value = "<span style='color: #64748b; font-size: 11px;'>Unmarked</span>";
            }
        }

        // 4. Working Hours styling
        if (column.fieldname === "working_hours") {
            if (data.working_hours && data.working_hours !== "-") {
                value = "<span style='font-weight: 600; color: #1e293b; font-size: 11.5px;'>" + data.working_hours + "</span>";
            } else {
                value = "<span style='color: #cbd5e1;'>-</span>";
            }
        }

        // 5. Clickable Google Maps Pin for Coordinates
        if ((column.fieldname === "check_in_lat_long" || column.fieldname === "check_out_lat_long") && value) {
            const raw = String(value).replace(/<[^>]*>/g, "").trim();
            if (raw && raw.includes(",")) {
                const parts = raw.split(",");
                const lat = parseFloat(parts[0].trim());
                const lon = parseFloat(parts[1].trim());
                if (!isNaN(lat) && !isNaN(lon) && lat !== 0 && lon !== 0) {
                    const shortCoords = `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
                    const mapsUrl = `https://www.google.com/maps?q=${lat},${lon}`;
                    value = `<a href="${mapsUrl}" target="_blank" rel="noopener noreferrer" style="color: #0284c7; text-decoration: none; font-weight: 500; font-size: 11px; display: inline-flex; align-items: center; gap: 3px;" title="Open in Google Maps (${raw})">📍 ${shortCoords}</a>`;
                }
            }
        }

        // 6. Day Status styling
        if (column.fieldname === "day_status" && value) {
            if (data.day_status === "On Leave") {
                value = "<span style='background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe; padding: 2px 6px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>On Leave</span>";
            } else if (data.day_status === "Present") {
                value = "<span style='background: #f0fdf4; color: #16a34a; border: 1px solid #dcfce7; padding: 2px 6px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>Present</span>";
            } else if (data.day_status === "Absent") {
                value = "<span style='background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; padding: 2px 6px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>Absent</span>";
            } else if (data.day_status === "Half Day") {
                value = "<span style='background: #fff7ed; color: #ea580c; border: 1px solid #ffedd5; padding: 2px 6px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>Half Day</span>";
            } else if (data.day_status === "Work From Home") {
                value = "<span style='background: #f0fdf4; color: #15803d; border: 1px solid #bbf7d0; padding: 2px 6px; border-radius: 4px; font-weight: 600; font-size: 10.5px;'>Work From Home</span>";
            } else {
                value = "<span style='color: #64748b; font-size: 11px;'>No Attendance record</span>";
            }
        }

        return value;
    },
};

function get_payroll_period_start() {
    let today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
    let year = today.getFullYear();
    let month = today.getMonth();
    if (today.getDate() < 26) {
        month = month - 1;
    }
    let start = new Date(year, month, 26);
    return frappe.datetime.obj_to_str(start);
}

function get_payroll_period_end() {
    let today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
    let year = today.getFullYear();
    let month = today.getMonth();
    if (today.getDate() >= 26) {
        month = month + 1;
    }
    let end = new Date(year, month, 25);
    return frappe.datetime.obj_to_str(end);
}
