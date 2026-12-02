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
		{"fieldname": "policy", "label": "Policy Name", "fieldtype": "Link", "options": "HR Policy", "width": 180},
		{"fieldname": "status", "label": "Status", "fieldtype": "Data", "width": 120},
		{"fieldname": "ack_date", "label": "Acknowledged Date", "fieldtype": "Date", "width": 130},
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

	policy_filters = {"is_active": 1}
	if filters.get("policy"):
		policy_filters["name"] = filters["policy"]

	policies = frappe.get_all(
		"HR Policy",
		filters=policy_filters,
		fields=["name", "policy_name"],
		order_by="policy_name asc",
	)

	# Map policy -> set of companies
	policy_companies = {}
	for p in policies:
		comps = frappe.get_all("HR Policy Company", filters={"parent": p.name}, pluck="company")
		policy_companies[p.name] = set(comps)

	# Fetch all submitted Policy Acknowledgements
	acks = frappe.get_all(
		"Policy Acknowledgement",
		filters={"docstatus": 1},
		fields=["policy", "employee", "date"],
	)
	ack_map = {}
	for a in acks:
		ack_map[(a.policy, a.employee)] = a.date

	status_filter = filters.get("status") or "All"
	rows = []
	total_applicable = 0
	total_ack = 0
	total_pending = 0

	for emp in employees:
		for p in policies:
			allowed_comps = policy_companies.get(p.name)
			if allowed_comps and emp.company not in allowed_comps:
				continue

			total_applicable += 1
			ack_date = ack_map.get((p.name, emp.name))
			is_ack = (p.name, emp.name) in ack_map

			if is_ack:
				total_ack += 1
				status_str = "Acknowledged"
			else:
				total_pending += 1
				status_str = "Pending"

			if status_filter != "All" and status_str != status_filter:
				continue

			rows.append({
				"employee": emp.name,
				"employee_name": emp.employee_name,
				"company": emp.company,
				"department": emp.department,
				"policy": p.name,
				"status": status_str,
				"ack_date": ack_date,
				"user_id": emp.user_id,
				"cell_number": emp.cell_number,
			})

	pct = round((total_ack / total_applicable) * 100, 1) if total_applicable else 0.0
	summary = [
		{"value": total_applicable, "label": "Total Applicable", "datatype": "Int"},
		{"value": total_ack, "label": "Acknowledged", "datatype": "Int", "indicator": "green"},
		{"value": total_pending, "label": "Pending", "datatype": "Int", "indicator": "red"},
		{"value": f"{pct}%", "label": "Completion %", "datatype": "Data", "indicator": "blue"},
	]

	return rows, summary
