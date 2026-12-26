from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, flt, get_fullname, getdate

from hrms.hr.doctype.leave_application.leave_application import (
	LeaveApplication,
	get_employee_leave_approver,
)


class CustomLeaveApplication(LeaveApplication):
	def notify(self, args):
		if frappe.are_emails_muted():
			return
		args = frappe._dict(args)
		# args -> message, message_to, subject
		if cint(self.follow_via_email):
			contact = args.message_to
			if not isinstance(contact, list):
				if not args.notify == "employee":
					contact = frappe.get_doc("User", contact).email or contact

			sender = dict()
			sender["email"] = (
				frappe.db.get_single_value("HR Settings", "sender_email")
				or frappe.get_doc("User", frappe.session.user).email
			)
			sender["full_name"] = get_fullname(sender["email"])

			try:
				frappe.sendmail(
					recipients=contact,
					sender=sender["email"],
					subject=args.subject,
					message=args.message,
				)
				frappe.msgprint(_("Email sent to {0}").format(contact))
			except Exception:
				pass

	def before_cancel(self):
		if self.status == "Approved":
			employee_user = frappe.db.get_value("Employee", self.employee, "user_id")
			if employee_user == frappe.session.user and frappe.session.user != "Administrator":
				frappe.throw(_("You cannot cancel your own approved Leave Application. Please contact your approver or HR."))
		super().before_cancel()

	def validate(self):
		if self.is_new() and self.employee and not self.leave_approver:
			approver = get_employee_leave_approver(self.employee)
			if approver:
				self.leave_approver = approver
		super().validate()
		self._validate_self_approval_hardening()
		self._validate_optional_leave_full_days()

	def _validate_self_approval_hardening(self):
		if self.status == "Approved":
			employee_user = frappe.db.get_value("Employee", self.employee, "user_id")
			if employee_user == frappe.session.user and frappe.session.user != "Administrator":
				frappe.throw(_("Self-approval for leaves is not allowed"))

	def _validate_optional_leave_full_days(self):
		if not self.leave_type:
			return
		if frappe.db.get_value("Leave Type", self.leave_type, "is_optional_leave"):
			if cint(self.half_day) == 1 or flt(self.total_leave_days) % 1 != 0:
				frappe.throw(_("Half day is not allowed for optional holidays. Please apply for full days only."))

	def on_update(self):
		super().on_update()
		self._auto_submit_after_decision()

	def _auto_submit_after_decision(self):
		"""The PWA's RequestActionSheet.vue sets status and docstatus in two
		separate requests (Approve/Reject, then a follow-up Submit), so a
		decision alone always used to leave the record at docstatus=0 --
		easy to forget the second step (this is what left HR-LAP-2026-00009/
		00011 stuck Approved but never submitted). validate()'s self-approval
		checks above already ran earlier in this same save and would have
		thrown before we ever get here, so calling submit() here can't bypass
		them -- it only finalizes a decision that already passed validation.

		Gated on the current user actually holding submit rights: on_update()
		fires on every save of an already-decided record, including edits
		that have nothing to do with the decision itself (a remark, an
		attachment). Without this check, self.submit() would throw
		PermissionError for a write-but-not-submit editor and break that
		unrelated edit entirely. Deliberately not ignore_permissions=True --
		that would auto-submit under anyone's edit regardless of whether
		submitting is appropriate for their role. If the editor lacks submit
		rights, skip silently and leave docstatus as it was; a submit-eligible
		user's later save still finalizes it."""
		if self.docstatus == 0 and self.status in ("Approved", "Rejected"):
			if frappe.has_permission(doc=self, ptype="submit"):
				self.submit()

	def on_submit(self):
		self._grace_freed_dates = []
		super().on_submit()
		if self._grace_freed_dates:
			self._reevaluate_late_lop_cycles(self._grace_freed_dates)

	def on_cancel(self):
		super().on_cancel()
		self._reevaluate_late_lop_cycles()

	def create_or_update_attendance(self, attendance_name, date):
		att_meta = frappe.get_meta("Attendance")
		has_late_lop = att_meta.has_field("custom_late_lop_applied")
		has_late_grace = att_meta.has_field("custom_late_grace_used")
		had_grace = False
		if attendance_name and has_late_grace:
			had_grace = bool(cint(frappe.db.get_value("Attendance", attendance_name, "custom_late_grace_used")))

		super().create_or_update_attendance(attendance_name, date)

		if attendance_name and (has_late_lop or has_late_grace):
			clear_update = {}
			if has_late_lop:
				clear_update["custom_late_lop_applied"] = 0
			if has_late_grace:
				clear_update["custom_late_grace_used"] = 0
			if cint(self.half_day) == 1 and att_meta.has_field("custom_absent_due_to_missing_checkout"):
				has_real_in = bool(
					frappe.db.exists(
						"Employee Checkin",
						{
							"employee": self.employee,
							"log_type": "IN",
							"custom_auto_closed": 0,
							"time": ["between", [f"{date} 00:00:00", f"{date} 23:59:59"]],
						},
					)
				)
				if has_real_in:
					clear_update["custom_absent_due_to_missing_checkout"] = 0
			frappe.db.set_value("Attendance", attendance_name, clear_update, update_modified=True)
			if had_grace:
				if not hasattr(self, "_grace_freed_dates") or self._grace_freed_dates is None:
					self._grace_freed_dates = []
				self._grace_freed_dates.append(getdate(date))

	def _reevaluate_late_lop_cycles(self, dates=None):
		from hrms_custom.hrms_custom.utils.late_lop_engine import evaluate_cycle, get_current_cycle_dates

		if not self.employee:
			return
		target_dates = list(dates) if dates is not None else []
		if not target_dates and self.from_date and self.to_date:
			cur = getdate(self.from_date)
			end = getdate(self.to_date)
			while cur <= end:
				target_dates.append(cur)
				cur += timedelta(days=1)

		seen_cycles = set()
		for d in target_dates:
			cs, ce = get_current_cycle_dates(d)
			if (cs, ce) not in seen_cycles:
				seen_cycles.add((cs, ce))
				evaluate_cycle(self.employee, cs, ce, apply=True)
