import frappe
from frappe.permissions import get_user_permissions

FULL_ACCESS_ROLES = {"Administrator", "System Manager", "HR Manager"}


def _get_allowed_companies(user):
	"""Return list of Company names granted via User Permission for this user."""
	user_perms = get_user_permissions(user) or {}
	company_perms = user_perms.get("Company") or []
	return [p.get("doc") for p in company_perms if p.get("doc")]


def _has_full_access(user):
	if not user or user == "Administrator":
		return True
	user_roles = set(frappe.get_roles(user))
	return bool(user_roles & FULL_ACCESS_ROLES)


def _get_permission_query_conditions(doctype, user=None):
	if not user:
		user = frappe.session.user

	if _has_full_access(user):
		return ""

	allowed_companies = _get_allowed_companies(user)
	if not allowed_companies:
		return ""

	escaped_companies = ", ".join(frappe.db.escape(c) for c in allowed_companies)
	escaped_user = frappe.db.escape(user)
	return f"(`tab{doctype}`.company IN ({escaped_companies}) OR `tab{doctype}`.owner = {escaped_user})"


def job_requisition_query(user=None):
	return _get_permission_query_conditions("Job Requisition", user)


def job_opening_query(user=None):
	return _get_permission_query_conditions("Job Opening", user)


def job_offer_query(user=None):
	return _get_permission_query_conditions("Job Offer", user)


def appointment_letter_query(user=None):
	return _get_permission_query_conditions("Appointment Letter", user)


def staffing_plan_query(user=None):
	return _get_permission_query_conditions("Staffing Plan", user)


def has_permission(doc, ptype="read", user=None):
	if not user:
		user = frappe.session.user

	if _has_full_access(user):
		return True

	if ptype == "create" or (hasattr(doc, "is_new") and doc.is_new()):
		return True

	allowed_companies = _get_allowed_companies(user)
	if not allowed_companies:
		return True

	doc_owner = doc.get("owner") if hasattr(doc, "get") else getattr(doc, "owner", None)
	if doc_owner == user:
		return True

	doc_company = doc.get("company") if hasattr(doc, "get") else getattr(doc, "company", None)
	if not doc_company or doc_company in allowed_companies:
		return True

	return False
