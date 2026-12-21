import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, fmt_money, formatdate


class IncrementLetter(Document):
	def validate(self):
		if flt(self.revised_ctc) <= 0:
			frappe.throw(_("Revised CTC (Annual) must be greater than zero."))

		current = flt(self.current_ctc)
		revised = flt(self.revised_ctc)
		self.increment_amount = revised - current
		if current > 0:
			self.increment_percentage = round((self.increment_amount / current) * 100.0, 2)
		else:
			self.increment_percentage = 0.0

	def on_submit(self):
		if self.update_employee_ctc and self.employee:
			updates = {"ctc": flt(self.revised_ctc)}
			if self.new_designation:
				updates["designation"] = self.new_designation
			frappe.db.set_value("Employee", self.employee, updates)

		if self.send_email_on_submit:
			self.send_increment_letter_mail()

	def on_cancel(self):
		if self.update_employee_ctc and self.employee and flt(self.current_ctc) > 0:
			updates = {"ctc": flt(self.current_ctc)}
			if self.new_designation and self.designation:
				updates["designation"] = self.designation
			frappe.db.set_value("Employee", self.employee, updates)

	def send_increment_letter_mail(self):
		recipient = frappe.db.get_value(
			"Employee",
			self.employee,
			["company_email", "user_id", "personal_email"],
			as_dict=True,
		)
		email = None
		if recipient:
			email = recipient.company_email or recipient.user_id or recipient.personal_email

		if not email:
			frappe.msgprint(
				_("No email address found for Employee {0}. Increment Letter email was not sent.").format(
					self.employee
				),
				indicator="orange",
				alert=True,
			)
			return

		eff_date = formatdate(self.effective_date, "dd MMMM, yyyy")
		revised_str = fmt_money(self.revised_ctc, currency="INR")
		subject = _("Compensation Revision / Increment Letter - Effective {0}").format(eff_date)

		message = f"""
		<div style="font-family: Arial, sans-serif; color: #222; line-height: 1.6; max-width: 600px;">
			<p>Dear {frappe.utils.escape_html(self.employee_name or self.employee)},</p>
			<p>Congratulations! In recognition of your valuable contribution and performance, we are pleased to inform you that your annual compensation (CTC) has been revised to <strong>{revised_str}</strong>, effective from <strong>{eff_date}</strong>.</p>
			<p>Please find your official Increment Letter attached to this email.</p>
			<p>We wish you continued success with {frappe.utils.escape_html(self.company or "the Company")}.</p>
			<p>Warm regards,<br><strong>HR Team</strong></p>
		</div>
		"""

		attachments = []
		file_name = f"Increment_Letter_{self.employee}_{self.name}.pdf"
		pdf_bytes = None
		try:
			from frappe.utils.pdf import get_pdf
			html = frappe.get_print(
				self.doctype,
				self.name,
				print_format="Increment Letter - Print",
				no_letterhead=1,
			)
			pdf_bytes = get_pdf(html)
		except Exception:
			pass

		if pdf_bytes:
			attachments.append({"fname": file_name, "fcontent": pdf_bytes})
			# Store signed PDF in Employee Documents (File attached to Employee)
			file_doc = frappe.get_doc({
				"doctype": "File",
				"file_name": file_name,
				"attached_to_doctype": "Employee",
				"attached_to_name": self.employee,
				"content": pdf_bytes,
				"is_private": 1,
			})
			file_doc.insert(ignore_permissions=True)
			self.db_set("stored_pdf", file_doc.file_url)
		else:
			try:
				attachments.append(
					frappe.attach_print(
						self.doctype,
						self.name,
						print_format="Increment Letter - Print",
						file_name=file_name,
					)
				)
			except Exception:
				pass

		frappe.sendmail(
			recipients=[email],
			subject=subject,
			message=message,
			attachments=attachments,
			reference_doctype=self.doctype,
			reference_name=self.name,
			now=True,
		)
		self.db_set("mail_sent", 1)


@frappe.whitelist()
def send_and_store_increment_letter(doc_name):
	doc = frappe.get_doc("Increment Letter", doc_name)
	doc.check_permission("read")
	if doc.docstatus != 1:
		frappe.throw(_("Please submit the Increment Letter before sending."))
	doc.send_increment_letter_mail()
	doc.reload()
	return {
		"mail_sent": doc.mail_sent,
		"stored_pdf": doc.stored_pdf,
	}


@frappe.whitelist()
def bulk_send_and_store_increment_letters(names):
	if isinstance(names, str):
		names = frappe.parse_json(names)
	sent, skipped = 0, []
	for name in names or []:
		doc = frappe.get_doc("Increment Letter", name)
		doc.check_permission("read")
		if doc.docstatus != 1:
			skipped.append(f"{name} (not submitted)")
			continue
		doc.send_increment_letter_mail()
		sent += 1
	return {"sent": sent, "skipped": skipped}
