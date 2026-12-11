frappe.ui.form.on("Contest Winner", {
	refresh(frm) {
		if (frm.doc.docstatus === 1) {
			const parts = [];
			if (frm.doc.mail_sent) {
				parts.push(__("Congratulations mail sent"));
			}
			if (frm.doc.additional_salary) {
				parts.push(__("Additional Salary: {0}", [frm.doc.additional_salary]));
			}
			if (parts.length) {
				frm.dashboard.set_headline(parts.join(" | "), "green");
			}
		}
	},
});
