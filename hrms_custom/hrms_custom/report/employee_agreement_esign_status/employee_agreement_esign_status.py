# Copyright (c) 2026, ASHWIN and contributors
# For license information, please see license.txt

import frappe


def execute(filters=None):
	filters = filters or {}
	columns = get_columns()
	data, summary = get_data(filters)
	return columns, data, None, None, summary


def get_columns():
	return [
		{"fieldname": "employee", "label": "Employee ID", "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": "Employee Name", "fieldtype": "Data", "width": 170},
		{"fieldname": "company", "label": "Company", "fieldtype": "Link", "options": "Company", "width": 200},
		{"fieldname": "department", "label": "Department", "fieldtype": "Link", "options": "Department", "width": 160},
		{"fieldname": "agreement", "label": "Agreement ID", "fieldtype": "Link", "options": "Employee Agreement", "width": 140},
		{"fieldname": "esign_status", "label": "eSign Status", "fieldtype": "Data", "width": 140},
		{"fieldname": "leegality_document_id", "label": "Leegality Doc ID", "fieldtype": "Data", "width": 160},
		{"fieldname": "signed_pdf", "label": "Signed PDF", "fieldtype": "Data", "width": 180},
		{"fieldname": "user_id", "label": "Email", "fieldtype": "Data", "width": 190},
		{"fieldname": "cell_number", "label": "Phone", "fieldtype": "Data", "width": 120},
	]


def get_data(filters):
	emp_filters = {"status": "Active"}
	if filters.get("company"):
		emp_filters["company"] = filters["company"]
	if filters.get("department"):
		emp_filters["department"] = filters["department"]

	employees = frappe.get_all(
		"Employee",
		filters=emp_filters,
		fields=["name", "employee_name", "company", "department", "user_id", "cell_number"],
		order_by="company asc, name asc",
	)

	agreements = frappe.get_all(
		"Employee Agreement",
		filters={"docstatus": ["<", 2]},
		fields=["name", "employee", "esign_status", "leegality_document_id", "signed_pdf", "docstatus", "modified"],
		order_by="modified desc",
	)

	ea_map = {}
	for ea in agreements:
		if ea.employee and ea.employee not in ea_map:
			ea_map[ea.employee] = ea

	status_filter = filters.get("esign_status") or "All"
	rows = []
	total = len(employees)
	signed_cnt = 0
	pending_cnt = 0
	not_created_failed_cnt = 0

	for emp in employees:
		ea = ea_map.get(emp.name)
		if not ea:
			st = "Not Created"
			not_created_failed_cnt += 1
		else:
			st = ea.esign_status or ("Signed" if ea.docstatus == 1 else "Not Sent")
			if st == "Signed":
				signed_cnt += 1
			elif st in ("Pending Employee", "Pending Employer"):
				pending_cnt += 1
			else:
				not_created_failed_cnt += 1

		if status_filter != "All" and st != status_filter:
			continue

		rows.append({
			"employee": emp.name,
			"employee_name": emp.employee_name,
			"company": emp.company,
			"department": emp.department,
			"agreement": ea.name if ea else None,
			"esign_status": st,
			"leegality_document_id": ea.leegality_document_id if ea else None,
			"signed_pdf": ea.signed_pdf if ea else None,
			"user_id": emp.user_id,
			"cell_number": emp.cell_number,
		})

	pct = round((signed_cnt / total) * 100, 1) if total else 0.0
	summary = [
		{"value": total, "label": "Total Active", "datatype": "Int"},
		{"value": signed_cnt, "label": "Signed", "datatype": "Int", "indicator": "green"},
		{"value": pending_cnt, "label": "Pending eSign", "datatype": "Int", "indicator": "orange"},
		{"value": not_created_failed_cnt, "label": "Not Created / Failed", "datatype": "Int", "indicator": "red"},
		{"value": f"{pct}%", "label": "Completion %", "datatype": "Data", "indicator": "blue"},
	]

	return rows, summary
