// Copyright (c) 2026, ASHWIN and contributors
// For license information, please see license.txt

frappe.ui.form.on("HR Policy", {
	refresh(frm) {
		if (!frm.is_new() && frm.doc.slug) {
			frm.add_custom_button(__("Copy Deep Link"), () => {
				const url = `${window.location.origin}/policies/${frm.doc.slug}`;
				frappe.utils.copy_to_clipboard(url);
				frappe.show_alert({
					message: __("Copied policy link: {0}", [url]),
					indicator: "green",
				});
			});

			frm.add_custom_button(__("Preview Policy Page"), () => {
				window.open(`/policies/${frm.doc.slug}`, "_blank");
			});
		}
	},
});
