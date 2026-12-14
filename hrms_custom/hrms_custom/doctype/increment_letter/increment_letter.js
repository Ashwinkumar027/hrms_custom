function recalc_increment(frm) {
	const current = flt(frm.doc.current_ctc);
	const revised = flt(frm.doc.revised_ctc);
	const diff = revised - current;
	frm.set_value("increment_amount", diff);
	frm.set_value("increment_percentage", current > 0 ? flt((diff / current) * 100, 2) : 0);
}

frappe.ui.form.on("Increment Letter", {
	refresh(frm) {
		if (!frm.is_new()) {
			frm.add_custom_button(__("Download PDF"), () => {
				const url =
					"/api/method/frappe.utils.print_format.download_pdf" +
					"?doctype=" + encodeURIComponent(frm.doc.doctype) +
					"&name=" + encodeURIComponent(frm.doc.name) +
					"&format=" + encodeURIComponent("Increment Letter - Print") +
					"&no_letterhead=1";
				window.open(url, "_blank");
			});
		}

		if (frm.doc.docstatus === 1) {
			frm.add_custom_button(__("Send Signed PDF & Store"), () => {
				frappe.confirm(
					__("Generate signed Increment Letter PDF, email it to {0}, and store it in Employee Documents?", [frm.doc.employee_name || frm.doc.employee]),
					() => {
						frappe.call({
							method: "hrms_custom.hrms_custom.doctype.increment_letter.increment_letter.send_and_store_increment_letter",
							args: { doc_name: frm.doc.name },
							freeze: true,
							freeze_message: __("Sending signed PDF & storing in Employee Documents..."),
							callback(r) {
								if (r.message) {
									frappe.show_alert({
										message: __("Signed PDF emailed and stored in Employee Documents."),
										indicator: "green",
									});
									frm.reload_doc();
								}
							},
						});
					}
				);
			}).addClass("btn-primary");
		}

		if (frm.doc.docstatus === 1 && frm.doc.mail_sent) {
			frm.dashboard.set_headline(__("Increment Letter submitted, emailed, and stored in Employee Documents."), "green");
		}
	},
	current_ctc(frm) {
		recalc_increment(frm);
	},
	revised_ctc(frm) {
		recalc_increment(frm);
	},
});
