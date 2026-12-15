frappe.ui.form.on("Compensatory Leave Request", {
    refresh(frm) {
        if (frm.is_new()) return;
        const st = frm.doc.custom_status || "Pending Approval";
        if (frm.doc.docstatus === 0 && !["Rejected", "Cancelled", "Approved"].includes(st)) {
            if (frm.doc.employee_name || frm.doc.employee) {
                const renderApproverButtons = () => {
                    frm.add_custom_button(__("Approve"), () => {
                        frappe.confirm(
                            __("Approve this Comp-Off Credit Request for {0}?", [frm.doc.employee_name || frm.doc.employee]),
                            () => {
                                frappe.call({
                                    method: "hrms_custom.api.compensatory_leave.approve_compensatory_leave_request",
                                    args: {
                                        docname: frm.doc.name,
                                        expected_modified: frm.doc.modified,
                                    },
                                    freeze: true,
                                    freeze_message: __("Approving..."),
                                    callback(r) {
                                        if (!r.exc) {
                                            frappe.show_alert({ message: __("Comp-Off Credit Request Approved"), indicator: "green" });
                                            frm.reload_doc();
                                        }
                                    },
                                });
                            }
                        );
                    }, __("Actions")).addClass("btn-primary");

                    frm.add_custom_button(__("Reject"), () => {
                        frappe.prompt(
                            [
                                {
                                    fieldname: "reason",
                                    fieldtype: "Small Text",
                                    label: __("Rejection Reason"),
                                    reqd: 1,
                                },
                            ],
                            (values) => {
                                frappe.call({
                                    method: "hrms_custom.api.compensatory_leave.reject_compensatory_leave_request",
                                    args: {
                                        docname: frm.doc.name,
                                        reason: values.reason,
                                        expected_modified: frm.doc.modified,
                                    },
                                    freeze: true,
                                    freeze_message: __("Rejecting..."),
                                    callback(r) {
                                        if (!r.exc) {
                                            frappe.show_alert({ message: __("Comp-Off Credit Request Rejected"), indicator: "orange" });
                                            frm.reload_doc();
                                        }
                                    },
                                });
                            },
                            __("Reject Comp-Off Credit Request"),
                            __("Reject")
                        );
                    }, __("Actions")).addClass("btn-danger");
                };

                if (frappe.session.user === "Administrator") {
                    renderApproverButtons();
                } else if (frm.doc.employee) {
                    frappe.db.get_value("Employee", frm.doc.employee, ["user_id", "leave_approver"], (r) => {
                        if (!r || r.user_id === frappe.session.user) return;
                        const isHR =
                            frappe.user.has_role("HR Manager") ||
                            frappe.user.has_role("HR User") ||
                            frappe.user.has_role("System Manager");
                        if (isHR || r.leave_approver === frappe.session.user || (frm.perm && frm.perm[0] && frm.perm[0].submit)) {
                            renderApproverButtons();
                        }
                    });
                }
            }
        }
    },
});
