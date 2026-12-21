import base64
import hashlib
import hmac
import json
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import frappe
from frappe import _


def _get_http_session():
	"""Create a resilient HTTP session with automatic retries on transient errors."""
	session = requests.Session()
	retry = Retry(
		total=3,
		backoff_factor=1,
		status_forcelist=[429, 500, 502, 503, 504],
		allowed_methods=["GET", "POST"],
	)
	adapter = HTTPAdapter(max_retries=retry)
	session.mount("https://", adapter)
	session.mount("http://", adapter)
	return session


def _get_settings(company):
	if not company or not frappe.db.exists("Offer Letter Print Settings", company):
		frappe.throw(_("Offer Letter Print Settings not configured for Company {0}").format(company))
	settings = frappe.get_doc("Offer Letter Print Settings", company)
	if not settings.enable_leegality_esign:
		frappe.throw(_("Leegality eSign is not enabled for Company {0}").format(company))
	auth_token = settings.get_password("leegality_auth_token")
	private_salt = settings.get_password("leegality_private_salt")
	if not auth_token or not settings.leegality_profile_id:
		frappe.throw(_("Leegality Auth Token and Profile ID are required in Offer Letter Print Settings."))
	return settings, auth_token, private_salt


@frappe.whitelist()
def send_for_esign(doc_name):
	"""Generate Employee Agreement PDF and send to Leegality for Aadhaar OTP eSign."""
	doc = frappe.get_doc("Employee Agreement", doc_name)
	settings, auth_token, _salt = _get_settings(doc.company)

	emp = frappe.db.get_value(
		"Employee",
		doc.employee,
		["employee_name", "user_id", "personal_email", "company_email", "cell_number"],
		as_dict=True,
	) or {}

	emp_email = emp.get("company_email") or emp.get("personal_email") or emp.get("user_id") or ""
	emp_phone = (emp.get("cell_number") or "").strip()
	if not emp_email and not emp_phone:
		frappe.throw(_("Employee must have an Email or Phone Number for Leegality eSign."))

	try:
		company_name = getattr(doc, "company", "")
		if company_name == "Corona Creative Solutions Private Limited":
			print_format = "Employee Agreement - Corona"
		elif company_name == "Anshul A Gupta & Associates":
			print_format = "Employee Agreement - AAGA"
		else:
			print_format = "Employee Agreement - Print"

		pdf_bytes = frappe.get_print(
			"Employee Agreement",
			doc.name,
			print_format,
			as_pdf=True,
		)
		pdf_b64 = base64.b64encode(pdf_bytes).decode("utf-8")

		invitees = [
			{
				"name": doc.aadhaar_name or doc.employee_name or emp.get("employee_name"),
				"email": emp_email,
				"phone": emp_phone,
			}
		]

		if settings.signatory_email or settings.signatory_phone:
			invitees.append(
				{
					"name": settings.signatory_name or "Authorized Signatory",
					"email": settings.signatory_email or "",
					"phone": settings.signatory_phone or "",
				}
			)

		base_url = (settings.leegality_base_url or "https://app1.leegality.com/api/v3.0").rstrip("/")
		payload = {
			"profileId": settings.leegality_profile_id,
			"redirectUrl": frappe.utils.get_url(f"/desk/employee-agreement/{doc.name}"),
			"file": {
				"name": f"Employee_Agreement_{doc.employee}.pdf",
				"file": pdf_b64,
			},
			"invitees": invitees,
			"irn": doc.name,
		}

		session = _get_http_session()
		resp = session.post(
			f"{base_url}/sign/request",
			headers={"X-Auth-Token": auth_token, "Content-Type": "application/json"},
			json=payload,
			timeout=(10, 30),
		)
		try:
			data = resp.json()
		except ValueError:
			frappe.log_error(
				title=f"Leegality Non-JSON Response: {doc.name}",
				message=f"URL: {base_url}/sign/request\nHTTP {resp.status_code}\nBody: {resp.text[:2000]}",
			)
			frappe.db.set_value("Employee Agreement", doc.name, "esign_status", "Failed")
			frappe.db.commit()
			frappe.throw(_("Leegality returned HTTP {0}. Please check Error Log and Base URL/Auth Token.").format(resp.status_code))
		if resp.status_code != 200 or data.get("status") == 0:
			frappe.log_error(
				title=f"Leegality API Error: {doc.name}",
				message=f"HTTP {resp.status_code}\nResponse: {json.dumps(data, indent=2)}",
			)
			frappe.db.set_value("Employee Agreement", doc.name, "esign_status", "Failed")
			frappe.db.commit()
			frappe.throw(_("Leegality API Error: {0}").format(data.get("messages") or resp.text))

		res_data = data.get("data") or {}
		document_id = res_data.get("documentId")
		inv_list = res_data.get("invitees") or []
		sign_url = inv_list[0].get("signUrl") if inv_list else ""

		frappe.db.set_value(
			"Employee Agreement",
			doc.name,
			{
				"leegality_document_id": document_id,
				"esign_url": sign_url,
				"esign_status": "Pending Employee",
			},
		)
		frappe.db.commit()
		return {"document_id": document_id, "sign_url": sign_url}
	except frappe.ValidationError:
		raise
	except Exception:
		frappe.log_error(
			title=f"Leegality send_for_esign Exception: {doc_name}",
			message=frappe.get_traceback(),
		)
		frappe.db.set_value("Employee Agreement", doc.name, "esign_status", "Failed")
		frappe.db.commit()
		frappe.throw(_("Failed to send agreement to Leegality. Please check Error Log."))


@frappe.whitelist(allow_guest=True)
def webhook():
	"""Fast-ack Leegality webhook: verify MAC, enqueue async processing, return 200 OK."""
	try:
		payload = frappe.request.get_json(silent=True) or {}
		document_id = payload.get("documentId") or (payload.get("data") or {}).get("documentId")
		if not document_id:
			frappe.log_error(
				title="Leegality Webhook: Missing documentId",
				message=json.dumps(payload, indent=2),
			)
			return {"status": "ignored", "reason": "missing documentId"}

		ea_name = frappe.db.get_value("Employee Agreement", {"leegality_document_id": document_id}, "name")
		if not ea_name:
			frappe.log_error(
				title=f"Leegality Webhook: Unknown documentId {document_id}",
				message=json.dumps(payload, indent=2),
			)
			return {"status": "ignored", "reason": "agreement not found"}

		company = frappe.db.get_value("Employee Agreement", ea_name, "company")
		_s, _t, private_salt = _get_settings(company)

		mac = payload.get("mac") or frappe.get_request_header("X-Leegality-Mac")
		if private_salt and mac:
			expected = hmac.new(private_salt.encode("utf-8"), document_id.encode("utf-8"), hashlib.sha256).hexdigest()
			if not hmac.compare_digest(expected, mac):
				frappe.log_error(
					title=f"Leegality Webhook: Invalid MAC for {ea_name}",
					message=f"documentId={document_id}\nmac={mac}",
				)
				frappe.throw(_("Invalid Leegality webhook signature"), frappe.PermissionError)

		frappe.enqueue(
			"hrms_custom.api.leegality.process_leegality_webhook",
			queue="long",
			ea_name=ea_name,
			enqueue_after_commit=True,
		)
		return {"status": "queued", "agreement": ea_name}
	except frappe.PermissionError:
		raise
	except Exception:
		frappe.log_error(
			title="Leegality Webhook Exception",
			message=frappe.get_traceback(),
		)
		return {"status": "error"}


def process_leegality_webhook(ea_name):
	"""Background worker to sync signed PDF and submit Employee Agreement."""
	try:
		doc = frappe.get_doc("Employee Agreement", ea_name)
		if doc.docstatus == 1 and doc.esign_status == "Signed":
			return {"esign_status": "Signed", "idempotent_skip": True}
		settings, auth_token, _salt = _get_settings(doc.company)
		return _sync_document_status(doc, settings, auth_token)
	except Exception:
		frappe.log_error(
			title=f"Leegality Async Processing Failed: {ea_name}",
			message=frappe.get_traceback(),
		)


@frappe.whitelist()
def check_esign_status(doc_name):
	"""Poll Leegality API for current signing status and download signed PDF if complete."""
	doc = frappe.get_doc("Employee Agreement", doc_name)
	if not doc.leegality_document_id:
		frappe.throw(_("No Leegality Document ID found on this agreement."))
	settings, auth_token, _ = _get_settings(doc.company)
	return _sync_document_status(doc, settings, auth_token)


def reconcile_pending_esigns():
	"""Hourly scheduler job: catch any pending agreements whose webhook was missed."""
	pending = frappe.get_all(
		"Employee Agreement",
		filters={
			"docstatus": 0,
			"esign_status": ["in", ["Pending Employee", "Pending Employer"]],
			"leegality_document_id": ["is", "set"],
		},
		pluck="name",
	)
	for ea_name in pending:
		try:
			doc = frappe.get_doc("Employee Agreement", ea_name)
			settings, auth_token, _salt = _get_settings(doc.company)
			_sync_document_status(doc, settings, auth_token)
		except Exception:
			frappe.log_error(
				title=f"Leegality Reconcile Failed: {ea_name}",
				message=frappe.get_traceback(),
			)


def _sync_document_status(doc, settings, auth_token):
	base_url = (settings.leegality_base_url or "https://app1.leegality.com/api/v3.0").rstrip("/")
	session = _get_http_session()
	resp = session.get(
		f"{base_url}/sign/request",
		params={"documentId": doc.leegality_document_id},
		headers={"X-Auth-Token": auth_token},
		timeout=(10, 30),
	)
	data = resp.json()
	res_data = data.get("data") or {}
	requests_list = res_data.get("requests") or []

	all_signed = bool(requests_list) and all(r.get("signed") for r in requests_list)
	emp_signed = bool(requests_list) and requests_list[0].get("signed")

	if all_signed:
		file_b64 = res_data.get("file")
		if not file_b64 and isinstance(res_data.get("files"), list) and res_data["files"]:
			first_f = res_data["files"][0]
			file_b64 = first_f.get("file") if isinstance(first_f, dict) else first_f

		pdf_content = base64.b64decode(file_b64) if file_b64 else None
		if not pdf_content and res_data.get("fileUrl"):
			pdf_resp = session.get(res_data["fileUrl"], timeout=(10, 30))
			if pdf_resp.status_code == 200:
				pdf_content = pdf_resp.content

		if pdf_content and not doc.signed_pdf:
			file_doc = frappe.get_doc(
				{
					"doctype": "File",
					"file_name": f"Signed_Employee_Agreement_{doc.employee}.pdf",
					"attached_to_doctype": "Employee Agreement",
					"attached_to_name": doc.name,
					"content": pdf_content,
					"is_private": 1,
				}
			)
			file_doc.insert(ignore_permissions=True)
			doc.signed_pdf = file_doc.file_url
		elif not pdf_content and not doc.signed_pdf:
			frappe.log_error(
				title=f"Leegality Signed PDF Missing: {doc.name}",
				message=f"Keys in res_data: {list(res_data.keys())}",
			)

		doc.esign_status = "Signed"
		doc.flags.ignore_permissions = True
		doc.flags.ignore_validate = True
		doc.flags.ignore_mandatory = True
		doc.save()
		if doc.docstatus == 0:
			doc.submit()

		# Auto-attach signed PDF to Employee profile
		if doc.signed_pdf and doc.employee:
			already_attached = frappe.db.exists(
				"File",
				{
					"attached_to_doctype": "Employee",
					"attached_to_name": doc.employee,
					"file_url": doc.signed_pdf,
				},
			)
			if not already_attached:
				emp_file = frappe.get_doc(
					{
						"doctype": "File",
						"file_url": doc.signed_pdf,
						"file_name": f"Signed_Employee_Agreement_{doc.employee}.pdf",
						"attached_to_doctype": "Employee",
						"attached_to_name": doc.employee,
						"is_private": 1,
					}
				)
				emp_file.insert(ignore_permissions=True)

		frappe.db.commit()
		return {"esign_status": "Signed", "signed_pdf": doc.signed_pdf}

	if emp_signed and doc.esign_status != "Pending Employer":
		frappe.db.set_value("Employee Agreement", doc.name, "esign_status", "Pending Employer")
		frappe.db.commit()
		return {"esign_status": "Pending Employer"}

	return {"esign_status": doc.esign_status}


@frappe.whitelist()
def bulk_send_for_esign(names):
	"""Bulk send selected Employee Agreements to Leegality for Aadhaar eSign."""
	if isinstance(names, str):
		names = json.loads(names)

	sent = []
	skipped = []
	failed = []

	for name in names or []:
		doc = frappe.db.get_value(
			"Employee Agreement",
			name,
			["name", "docstatus", "esign_status"],
			as_dict=True,
		)
		if not doc or doc.docstatus != 0 or doc.esign_status in ("Pending Employee", "Pending Employer", "Signed"):
			skipped.append(name)
			continue
		try:
			send_for_esign(name)
			sent.append(name)
		except Exception:
			frappe.log_error(
				title=f"Leegality Bulk Send Failed: {name}",
				message=frappe.get_traceback(),
			)
			failed.append(name)

	return {"sent": sent, "skipped": skipped, "failed": failed}
