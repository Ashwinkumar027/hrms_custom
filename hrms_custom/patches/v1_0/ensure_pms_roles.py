import frappe


def execute():
	"""Ensure PMS Final Approver role exists before model sync so Page JSON sync succeeds."""
	if not frappe.db.exists("Role", "PMS Final Approver"):
		frappe.get_doc(
			{
				"doctype": "Role",
				"role_name": "PMS Final Approver",
				"desk_access": 1,
			}
		).insert(ignore_permissions=True)
