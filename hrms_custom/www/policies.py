import frappe


def get_context(context):
	context.no_cache = 1
	slug = frappe.form_dict.get("slug")

	if frappe.session.user == "Guest":
		target = f"/policies/{slug}" if slug else "/policies"
		frappe.local.flags.redirect_location = f"/login?redirect-to={target}"
		raise frappe.Redirect

	emp = frappe.db.get_value(
		"Employee",
		{"user_id": frappe.session.user, "status": "Active"},
		["name", "employee_name", "company"],
		as_dict=True,
	)
	context.emp = emp
	context.slug = slug

	if not emp:
		context.error_msg = "No active Employee profile is linked to your user account."
		return

	# Fetch active policies applicable to the employee's company
	all_policies = frappe.get_all(
		"HR Policy",
		filters={"is_active": 1},
		fields=["name", "policy_name", "slug", "policy_pdf"],
		order_by="policy_name asc",
	)

	applicable = []
	for p in all_policies:
		companies = frappe.get_all(
			"HR Policy Company",
			filters={"parent": p.name},
			pluck="company",
		)
		if not companies or emp.company in companies:
			ack = frappe.db.get_value(
				"Policy Acknowledgement",
				{"policy": p.name, "employee": emp.name, "docstatus": 1},
				["name", "date"],
				as_dict=True,
			)
			p["acknowledged"] = bool(ack)
			p["ack_date"] = ack.date if ack else None
			applicable.append(p)

	context.policies = applicable

	if slug:
		selected = next((p for p in applicable if p.slug == slug or p.name == slug), None)
		if not selected:
			context.error_msg = "Policy not found or not applicable to your company."
			return
		context.selected_policy = selected
