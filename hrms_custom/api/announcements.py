import frappe
from frappe.utils import today


@frappe.whitelist()
def get_active_announcements(limit=20):
	"""Return active, non-expired HR Announcements filtered by the logged-in employee's company & branch."""
	user = frappe.session.user
	emp = None
	if user and user not in ("Administrator", "Guest"):
		emp = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, ["company", "branch"], as_dict=True)
	emp_company = emp.company if emp else None
	emp_branch = emp.branch if emp else None

	today_str = today()
	rows = frappe.get_all(
		"HR Announcement",
		filters={
			"is_active": 1,
			"publish_date": ["<=", today_str],
		},
		fields=[
			"name",
			"title",
			"category",
			"company",
			"branch",
			"publish_date",
			"expiry_date",
			"is_pinned",
			"message",
			"attachment",
		],
		order_by="is_pinned desc, publish_date desc, modified desc",
		limit_page_length=int(limit) * 3,
	)

	result = []
	for r in rows:
		if r.expiry_date and str(r.expiry_date) < today_str:
			continue
		if r.company and emp_company and r.company != emp_company:
			continue
		if r.branch and emp_branch and r.branch != emp_branch:
			continue
		result.append(r)
		if len(result) >= int(limit):
			break

	return result
