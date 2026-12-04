// Copyright (c) 2026, ASHWIN and contributors
// For license information, please see license.txt

frappe.query_reports["Employee Agreement eSign Status"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
		},
		{
			fieldname: "department",
			label: __("Department"),
			fieldtype: "Link",
			options: "Department",
		},
		{
			fieldname: "esign_status",
			label: __("eSign Status"),
			fieldtype: "Select",
			options: "All\nNot Created\nNot Sent\nPending Employee\nPending Employer\nSigned\nFailed",
			default: "All",
		},
	],
	formatter: function (value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "esign_status" && data) {
			if (data.esign_status === "Signed") {
				value = `<span class="indicator-pill green">${value}</span>`;
			} else if (["Pending Employee", "Pending Employer"].includes(data.esign_status)) {
				value = `<span class="indicator-pill orange">${value}</span>`;
			} else {
				value = `<span class="indicator-pill red">${value}</span>`;
			}
		}
		if (column.fieldname === "signed_pdf" && data && data.signed_pdf) {
			const url = frappe.utils.escape_html(data.signed_pdf);
			const emp = frappe.utils.escape_html(data.employee_name || data.employee || "Signed Agreement");
			value = `<a href="#" onclick="event.preventDefault(); const d = new frappe.ui.Dialog({title: '${emp} — Signed PDF', size: 'extra-large', fields: [{fieldtype: 'HTML', fieldname: 'pdf_html', options: '<iframe src=\\'${url}\\' style=\\'width:100%;height:78vh;border:none;\\'></iframe>'}]}); d.show();">Preview</a> &nbsp;|&nbsp; <a href="${url}" download>Download</a>`;
		}
		return value;
	},
};
