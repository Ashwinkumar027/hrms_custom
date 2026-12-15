import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    create_custom_fields(
        {
            "Attendance Request": [
                {
                    "fieldname": "custom_pre_request_attendance_state",
                    "label": "Pre-Request Attendance State",
                    "fieldtype": "Small Text",
                    "insert_after": "explanation",
                    "hidden": 1,
                    "read_only": 1,
                    "no_copy": 1,
                    "allow_on_submit": 1,
                    "module": "HRMS custom",
                }
            ]
        },
        update=True,
    )
    frappe.clear_cache(doctype="Attendance Request")
