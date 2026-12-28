import frappe
from frappe import _

from hrms_custom.hrms_custom.utils.pms_utils import is_hr_admin


def execute(filters: dict | None = None):
	if not is_hr_admin():
		frappe.throw(_("Only HR Manager or System Manager can access the PMS Email Log report."), frappe.PermissionError)

	filters = frappe._dict(filters or {})
	columns = get_columns()
	data = get_data(filters)
	summary = get_report_summary(data)
	return columns, data, None, None, summary


def get_columns() -> list[dict]:
	return [
		{"fieldname": "sent_on", "label": _("Sent On"), "fieldtype": "Datetime", "width": 160},
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": _("Employee Name"), "fieldtype": "Data", "width": 150},
		{"fieldname": "recipient_email", "label": _("Recipient Email"), "fieldtype": "Data", "width": 200},
		{"fieldname": "appraisal_cycle", "label": _("Cycle"), "fieldtype": "Link", "options": "Appraisal Cycle", "width": 140},
		{"fieldname": "appraisal", "label": _("Appraisal"), "fieldtype": "Link", "options": "Appraisal", "width": 140},
		{"fieldname": "mail_type", "label": _("PMS Mail Type"), "fieldtype": "Data", "width": 175},
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 140},
		{"fieldname": "error_message", "label": _("Error Reason"), "fieldtype": "Data", "width": 240},
		{"fieldname": "email_queue", "label": _("Email Queue"), "fieldtype": "Link", "options": "Email Queue", "width": 135},
	]


def _resolve_effective_status(log_status: str | None, eq_status: str | None) -> str:
	if eq_status == "Sent":
		return "Sent"
	if eq_status == "Error":
		return "Failed"
	if eq_status in ("Not Sent", "Sending"):
		return "Queued"
	return log_status or "Queued"


def get_data(filters: frappe._dict) -> list[dict]:
	conditions = ["1=1"]
	params = {}

	for key in ("appraisal_cycle", "employee", "mail_type"):
		if filters.get(key):
			conditions.append(f"log.{key} = %({key})s")
			params[key] = filters.get(key)

	where_sql = " AND ".join(conditions)
	raw_rows = frappe.db.sql(
		f"""
		SELECT
			log.name,
			log.sent_on,
			log.employee,
			COALESCE(NULLIF(log.employee_name, ''), emp.employee_name, log.employee) AS employee_name,
			log.recipient_email,
			log.appraisal_cycle,
			log.appraisal,
			log.mail_type,
			log.status AS log_status,
			log.email_queue,
			log.error_message AS log_error,
			eq.status AS eq_status,
			eq.error AS eq_error
		FROM `tabPMS Email Log` log
		LEFT JOIN `tabEmployee` emp ON emp.name = log.employee
		LEFT JOIN `tabEmail Queue` eq ON eq.name = log.email_queue
		WHERE {where_sql}
		ORDER BY log.sent_on DESC
		LIMIT 5000
		""",
		params,
		as_dict=True,
	)

	status_filter = filters.get("status")
	result = []
	for row in raw_rows:
		effective_status = _resolve_effective_status(row.log_status, row.eq_status)
		if status_filter and effective_status != status_filter:
			continue
		err_raw = (row.eq_error or row.log_error or "").strip()
		if len(err_raw) > 300:
			err_raw = err_raw[:297] + "..."
		result.append(
			{
				"sent_on": row.sent_on,
				"employee": row.employee,
				"employee_name": row.employee_name,
				"recipient_email": row.recipient_email or "-",
				"appraisal_cycle": row.appraisal_cycle,
				"appraisal": row.appraisal,
				"mail_type": row.mail_type,
				"status": effective_status,
				"error_message": err_raw,
				"email_queue": row.email_queue,
			}
		)
	return result


def get_report_summary(data: list[dict]) -> list[dict]:
	total = len(data)
	sent = sum(1 for r in data if r.get("status") == "Sent")
	queued = sum(1 for r in data if r.get("status") == "Queued")
	failed_or_skipped = sum(1 for r in data if r.get("status") in ("Failed", "Skipped - No Email"))
	unique_emps = len({r.get("employee") for r in data if r.get("employee")})

	return [
		{"value": total, "indicator": "Blue", "label": _("Total PMS Emails"), "datatype": "Int"},
		{"value": sent, "indicator": "Green", "label": _("Sent"), "datatype": "Int"},
		{"value": queued, "indicator": "Light Blue", "label": _("Queued"), "datatype": "Int"},
		{"value": failed_or_skipped, "indicator": "Red", "label": _("Failed / Skipped"), "datatype": "Int"},
		{"value": unique_emps, "indicator": "Purple", "label": _("Unique Employees Notified"), "datatype": "Int"},
	]
