import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


class HRAnnouncement(Document):
	def validate(self):
		if self.for_all_companies:
			self.company = None
		if self.expiry_date and self.publish_date and getdate(self.expiry_date) < getdate(self.publish_date):
			frappe.throw(_("Expiry Date cannot be before Publish Date."))
