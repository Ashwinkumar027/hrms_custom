import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    create_custom_fields(
        {
            "Attendance Request": [
                {
                    "fieldname": "custom_from_time",
                    "label": "From Time",
                    "fieldtype": "Time",
                    "insert_after": "to_date",
                    "depends_on": "eval:['Regularization', 'On Duty'].includes(doc.reason)",
                    "mandatory_depends_on": "eval:['Regularization', 'On Duty'].includes(doc.reason)",
                    "module": "HRMS custom",
                },
                {
                    "fieldname": "custom_to_time",
                    "label": "To Time",
                    "fieldtype": "Time",
                    "insert_after": "custom_from_time",
                    "depends_on": "eval:['Regularization', 'On Duty'].includes(doc.reason)",
                    "mandatory_depends_on": "eval:['Regularization', 'On Duty'].includes(doc.reason)",
                    "module": "HRMS custom",
                },
            ]
        },
        update=True,
    )
    frappe.clear_cache(doctype="Attendance Request")
