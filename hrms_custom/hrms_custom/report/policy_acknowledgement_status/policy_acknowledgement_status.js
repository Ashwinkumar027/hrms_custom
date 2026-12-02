// Copyright (c) 2026, ASHWIN and contributors
// For license information, please see license.txt

frappe.query_reports["Policy Acknowledgement Status"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
		},
		{
			fieldname: "policy",
			label: __("Policy"),
			fieldtype: "Link",
			options: "HR Policy",
		},
		{
			fieldname: "department",
			label: __("Department"),
			fieldtype: "Link",
			options: "Department",
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: "All\nAcknowledged\nPending",
			default: "All",
		},
	],
	formatter: function (value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "status" && data) {
			if (data.status === "Acknowledged") {
				value = `<span class="indicator-pill green">${value}</span>`;
			} else if (data.status === "Pending") {
				value = `<span class="indicator-pill red">${value}</span>`;
			}
		}
		return value;
	},
};
