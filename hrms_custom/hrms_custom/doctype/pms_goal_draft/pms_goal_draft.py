import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from hrms_custom.hrms_custom.utils.pms_utils import (
	format_kpi_rating_slabs,
	get_employee_for_user,
	is_hr_admin,
)


class PMSGoalDraft(Document):
	def validate(self):
		total_weightage = 0.0
		for row in self.get("custom_pms_kpis") or []:
			if flt(row.target_kpi) <= 0:
				frappe.throw(_("Row {0}: Target KPI must be a positive number.").format(row.idx))
			if flt(row.weightage) <= 0:
				frappe.throw(_("Row {0}: Weightage (%) must be greater than 0.").format(row.idx))
			total_weightage += flt(row.weightage)
			row.rating_slabs_info = format_kpi_rating_slabs(row.target_kpi)

		if flt(total_weightage, 2) > 100.0:
			frappe.throw(
				_("Total KPI weightage cannot exceed 100%. Currently it is {0}%.").format(flt(total_weightage, 2)),
				title=_("Invalid Weightage"),
			)

	@frappe.whitelist()
	def copy_from_previous_appraisal(self):
		"""Copy KRA, KPI, Target, and Weightage from the employee's latest Appraisal into this draft."""
		if not is_hr_admin():
			current_emp = get_employee_for_user()
			if current_emp != self.employee:
				frappe.throw(_("You can only copy goals into your own PMS Goal Draft."), frappe.PermissionError)

		latest_appraisal = frappe.db.get_value(
			"Appraisal",
			{"employee": self.employee, "docstatus": ["!=", 2], "custom_pms_enabled": 1},
			"name",
			order_by="creation desc",
		)
		if not latest_appraisal:
			frappe.throw(_("No previous PMS Appraisal found for {0}.").format(self.employee_name or self.employee))

		prev_rows = frappe.get_all(
			"PMS KPI Row",
			filters={"parent": latest_appraisal, "parenttype": "Appraisal"},
			fields=["perspective", "kra", "kpi_description", "target_kpi", "weightage"],
			order_by="idx asc",
		)
		if not prev_rows:
			frappe.throw(_("Previous Appraisal {0} has no KRA/KPI rows to copy.").format(latest_appraisal))

		self.set("custom_pms_kpis", [])
		for r in prev_rows:
			self.append(
				"custom_pms_kpis",
				{
					"perspective": r.perspective,
					"kra": r.kra,
					"kpi_description": r.kpi_description,
					"target_kpi": r.target_kpi,
					"weightage": r.weightage,
				},
			)
		self.status = "Draft"
		self.save(ignore_permissions=True)
		return self
