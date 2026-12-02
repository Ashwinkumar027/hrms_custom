frappe.ui.form.on("Attendance Request", {
	onload(frm) {
		frm.ignore_doctypes_on_cancel_all = ["Attendance"];
	},
	refresh(frm) {
		frm.ignore_doctypes_on_cancel_all = ["Attendance"];
	},
});
