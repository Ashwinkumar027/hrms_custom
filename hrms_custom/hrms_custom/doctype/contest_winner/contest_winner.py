import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import fmt_money


class ContestWinner(Document):
	def validate(self):
		if self.prize_amount is None or self.prize_amount <= 0:
			frappe.throw(_("Prize / Incentive Amount must be greater than zero."))

	def on_submit(self):
		self.create_additional_salary()
		self.send_congratulations_mail()

	def on_cancel(self):
		if self.additional_salary and frappe.db.exists("Additional Salary", self.additional_salary):
			add_sal = frappe.get_doc("Additional Salary", self.additional_salary)
			if add_sal.docstatus == 1:
				add_sal.cancel()

	def create_additional_salary(self):
		add_sal = frappe.get_doc({
			"doctype": "Additional Salary",
			"employee": self.employee,
			"company": self.company,
			"salary_component": self.salary_component,
			"amount": self.prize_amount,
			"payroll_date": self.payroll_date,
			"overwrite_salary_structure_amount": 0,
		})
		add_sal.insert(ignore_permissions=True)
		add_sal.submit()
		self.db_set("additional_salary", add_sal.name)

	def send_congratulations_mail(self):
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
				_("No email address found for Employee {0}. Congratulations mail was not sent.").format(
					self.employee
				),
				indicator="orange",
				alert=True,
			)
			return

		amount_str = fmt_money(self.prize_amount, currency="INR")
		subject = _("Congratulations! You're a Winner in {0}").format(self.contest_name)

		remarks_row = (
			f"<p><strong>Achievement:</strong> {frappe.utils.escape_html(self.remarks)}</p>"
			if self.remarks
			else ""
		)
		period_text = f" ({frappe.utils.escape_html(self.contest_period)})" if self.contest_period else ""
		award_text = (
			f"<strong>{frappe.utils.escape_html(self.award_position)}</strong> in "
			if self.award_position
			else "a winner in "
		)

		message = f"""
		<div style="font-family: Arial, sans-serif; color: #222; line-height: 1.6; max-width: 600px;">
			<p>Dear {frappe.utils.escape_html(self.employee_name or self.employee)},</p>
			<p>Congratulations! We are pleased to announce that you have been selected as {award_text}<strong>{frappe.utils.escape_html(self.contest_name)}</strong>{period_text}.</p>
			{remarks_row}
			<p><strong>Reward Amount:</strong> {amount_str}</p>
			<p>Your reward amount will be credited along with your upcoming salary under <strong>Additional Salary</strong> in your payslip.</p>
			<p>Thank you for your dedication and keep up the great work!</p>
			<p>Warm regards,<br><strong>HR Team</strong></p>
		</div>
		"""

		frappe.sendmail(
			recipients=[email],
			subject=subject,
			message=message,
			reference_doctype=self.doctype,
			reference_name=self.name,
			now=True,
		)
		self.db_set("mail_sent", 1)
