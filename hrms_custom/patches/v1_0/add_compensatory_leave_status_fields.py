import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.permissions import add_permission, update_permission_property


def execute():
    create_custom_fields(
        {
            "Compensatory Leave Request": [
                {
                    "fieldname": "custom_status",
                    "label": "Status",
                    "fieldtype": "Select",
                    "options": "Pending Approval\nApproved\nRejected\nCancelled",
                    "default": "Pending Approval",
                    "insert_after": "reason",
                    "read_only": 1,
                    "allow_on_submit": 1,
                    "in_list_view": 1,
                    "in_standard_filter": 1,
                    "no_copy": 1,
                    "module": "HRMS custom",
                },
                {
                    "fieldname": "custom_rejection_reason",
                    "label": "Rejection Reason",
                    "fieldtype": "Small Text",
                    "insert_after": "custom_status",
                    "read_only": 1,
                    "allow_on_submit": 1,
                    "no_copy": 1,
                    "depends_on": "eval:doc.custom_status=='Rejected' || doc.custom_rejection_reason",
                    "module": "HRMS custom",
                },
            ]
        },
        update=True,
    )

    # Backfill existing Compensatory Leave Request rows (including rows that received column default)
    frappe.db.sql(
        """
        UPDATE `tabCompensatory Leave Request`
        SET custom_status = CASE
            WHEN docstatus = 1 THEN 'Approved'
            WHEN docstatus = 2 THEN 'Cancelled'
            ELSE 'Pending Approval'
        END
        WHERE COALESCE(custom_status, '') = ''
           OR (docstatus IN (1, 2) AND custom_status = 'Pending Approval')
        """
    )

    # Ensure Leave Approver has read permission on Compensatory Leave Request
    if not frappe.db.exists("Custom DocPerm", {"parent": "Compensatory Leave Request", "role": "Leave Approver", "permlevel": 0}):
        add_permission("Compensatory Leave Request", "Leave Approver", 0)
    update_permission_property("Compensatory Leave Request", "Leave Approver", 0, "read", 1)

    # Allow permission_query_conditions + has_permission to govern subordinate visibility
    # without self-only Employee User Permission blocking Leave Approvers in Desk List View
    make_property_setter(
        "Compensatory Leave Request",
        "employee",
        "ignore_user_permissions",
        1,
        "Check",
        validate_fields_for_doctype=False,
    )

    frappe.clear_cache(doctype="Compensatory Leave Request")
