frappe.ui.form.on("HR Announcement", {
	refresh(frm) {
		if (!frm.is_new() && frm.doc.is_active) {
			frm.dashboard.set_headline(__("Active announcement visible on Employee Notice Board."), "blue");
		}
	},
});
