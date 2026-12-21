frappe.listview_settings["Increment Letter"] = {
	onload(listview) {
		listview.page.add_action_item(__("Bulk Send Signed PDF & Store"), () => {
			const names = listview.get_checked_items(true);
			if (!names.length) {
				frappe.msgprint(__("Please select at least one submitted Increment Letter."));
				return;
			}
			frappe.confirm(
				__("Send signed PDF & store in Employee Documents for {0} selected record(s)?", [names.length]),
				() => {
					frappe.call({
						method: "hrms_custom.hrms_custom.doctype.increment_letter.increment_letter.bulk_send_and_store_increment_letters",
						args: { names },
						freeze: true,
						freeze_message: __("Dispatching Increment Letters..."),
						callback(r) {
							if (r.message) {
								const { sent, skipped } = r.message;
								let msg = __("Sent & stored {0} Increment Letter(s).", [sent]);
								if (skipped && skipped.length) {
									msg += "<br>" + __("Skipped: {0}", [skipped.join(", ")]);
								}
								frappe.msgprint(msg);
								listview.refresh();
							}
						},
					});
				}
			);
		});
	},
};
