frappe.listview_settings["Employee Agreement"] = {
	onload(listview) {
		const is_hr = frappe.user_roles.some(r => ["HR Manager", "HR User", "System Manager", "Administrator"].includes(r));
		if (is_hr) {
			listview.page.add_inner_button(__("Download All Agreements (ZIP)"), function () {
				window.open(frappe.urllib.get_full_url(
					"/api/method/hrms_custom.hrms_custom.doctype.employee_agreement.employee_agreement.download_all_agreements_zip"
				));
			});

			listview.page.add_action_item(__("Send for Aadhaar eSign"), function () {
				const selected = listview.get_checked_items(true);
				if (!selected.length) {
					frappe.msgprint(__("Please select at least one Employee Agreement."));
					return;
				}
				frappe.call({
					method: "hrms_custom.api.leegality.bulk_send_for_esign",
					args: { names: selected },
					freeze: true,
					freeze_message: __("Sending selected agreements to Leegality..."),
					callback: function (r) {
						if (r && r.message) {
							const res = r.message;
							frappe.msgprint({
								title: __("Bulk eSign Dispatch Complete"),
								indicator: res.failed.length ? "orange" : "green",
								message: __("Sent: <b>{0}</b><br>Skipped: <b>{1}</b><br>Failed: <b>{2}</b>", [
									res.sent.length,
									res.skipped.length,
									res.failed.length,
								]),
							});
							listview.refresh();
						}
					},
				});
			});
		}
	}
};
