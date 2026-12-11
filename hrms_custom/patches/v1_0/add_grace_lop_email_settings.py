import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    create_custom_fields(
        {
            "HR Settings": [
                {
                    "fieldname": "custom_enable_grace_lop_email",
                    "label": "Enable Grace & Late LOP Daily Email",
                    "fieldtype": "Check",
                    "default": "0",
                    "insert_after": "custom_enable_lop_summary_email",
                    "module": "HRMS custom",
                },
                {
                    "fieldname": "custom_grace_lop_email_start_date",
                    "label": "Grace & Late LOP Email Start Date",
                    "fieldtype": "Date",
                    "insert_after": "custom_enable_grace_lop_email",
                    "depends_on": "eval:doc.custom_enable_grace_lop_email",
                    "module": "HRMS custom",
                },
            ]
        },
        update=True,
    )
    frappe.clear_cache(doctype="HR Settings")
