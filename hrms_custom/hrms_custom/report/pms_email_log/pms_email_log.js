frappe.query_reports["PMS Email Log"] = {
	filters: [
		{
			fieldname: "appraisal_cycle",
			label: __("Appraisal Cycle"),
			fieldtype: "Link",
			options: "Appraisal Cycle",
		},
		{
			fieldname: "employee",
			label: __("Employee"),
			fieldtype: "Link",
			options: "Employee",
		},
		{
			fieldname: "mail_type",
			label: __("Mail Type"),
			fieldtype: "Select",
			options: [
				"",
				"Cycle Launch",
				"Goals Submitted",
				"Goals Approved",
				"Goals Rejected",
				"Self-Rating Submitted",
				"Appraiser Review Submitted",
				"Reviewer Sent Back",
				"Final Calibration Ready",
				"Final Result",
				"Stage Reminder",
				"Stage Expired",
				"Escalation Level 1",
				"Escalation Level 2",
			].join("\n"),
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: "\nSent\nQueued\nFailed\nSkipped - No Email",
		},
	],

	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "status" && data) {
			const status = data.status || "";
			let color = "#475569";
			let bg = "#f1f5f9";
			if (status === "Sent") {
				color = "#166534";
				bg = "#dcfce7";
			} else if (status === "Queued") {
				color = "#075985";
				bg = "#e0f2fe";
			} else if (status === "Failed") {
				color = "#991b1b";
				bg = "#fee2e2";
			} else if (status === "Skipped - No Email") {
				color = "#92400e";
				bg = "#fef3c7";
			}
			return `<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:11.5px;font-weight:600;color:${color};background:${bg};">${frappe.utils.escape_html(status)}</span>`;
		}
		return value;
	},
};
