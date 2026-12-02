# Copyright (c) 2026, ASHWIN and contributors
# For license information, please see license.txt

import re
import frappe
from frappe.model.document import Document
from frappe.utils import today


class HRPolicy(Document):
	def before_save(self):
		if self.policy_name and not self.slug:
			slug = re.sub(r"[^a-z0-9]+", "-", self.policy_name.strip().lower()).strip("-")
			self.slug = slug
		if self.slug:
			self.deep_link = f"/policies/{self.slug}"


@frappe.whitelist()
def acknowledge_policy(policy, read_confirmed=1):
	"""Create and submit a Policy Acknowledgement for the logged-in employee."""
	if not frappe.utils.cint(read_confirmed):
		frappe.throw("Please confirm that you have read and understood the policy.")

	emp = frappe.db.get_value(
		"Employee",
		{"user_id": frappe.session.user, "status": "Active"},
		["name", "employee_name"],
		as_dict=True,
	)
	if not emp:
		frappe.throw("No active Employee profile is linked to your user account.")

	existing_submitted = frappe.db.exists(
		"Policy Acknowledgement",
		{"policy": policy, "employee": emp.name, "docstatus": 1},
	)
	if existing_submitted:
		return {"status": "already_signed", "name": existing_submitted}

	existing_draft = frappe.db.exists(
		"Policy Acknowledgement",
		{"policy": policy, "employee": emp.name, "docstatus": 0},
	)
	if existing_draft:
		doc = frappe.get_doc("Policy Acknowledgement", existing_draft)
		doc.status = "Signed"
		doc.read_confirmed = 1
		doc.date = today()
		doc.flags.ignore_permissions = True
		doc.save()
		doc.submit()
		frappe.db.commit()
		return {"status": "signed", "name": doc.name}

	doc = frappe.get_doc(
		{
			"doctype": "Policy Acknowledgement",
			"policy": policy,
			"employee": emp.name,
			"status": "Signed",
			"read_confirmed": 1,
			"date": today(),
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	frappe.db.commit()
	return {"status": "signed", "name": doc.name}
