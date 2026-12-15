import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter


def execute():
    make_property_setter(
        "Shift Assignment",
        "shift_location",
        "allow_on_submit",
        1,
        "Check",
        validate_fields_for_doctype=False,
    )

    create_custom_fields(
        {
            "Shift Assignment": [
                {
                    "fieldname": "custom_allowed_shift_locations",
                    "label": "Allowed Shift Locations",
                    "fieldtype": "Table",
                    "options": "Employee Allowed Shift Location Detail",
                    "insert_after": "shift_location",
                    "allow_on_submit": 1,
                    "module": "HRMS custom",
                }
            ]
        },
        update=True,
    )
    frappe.clear_cache(doctype="Shift Assignment")
