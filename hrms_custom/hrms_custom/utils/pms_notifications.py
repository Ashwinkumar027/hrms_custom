from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt, get_url_to_form, getdate, now_datetime, today

from hrms_custom.hrms_custom.utils.pms_utils import get_effective_stage_deadline
from hrms_custom.utils.email_utils import get_hr_sender


def _get_employee_email(employee: str | None) -> str | None:
	if not employee:
		return None
	vals = frappe.db.get_value(
		"Employee",
		employee,
		["company_email", "user_id", "personal_email"],
		as_dict=True,
	)
	if not vals:
		return None
	return vals.company_email or vals.user_id or vals.personal_email


def _build_button_html(url: str, label: str) -> str:
	return (
		f'<p style="margin:20px 0;">'
		f'<a href="{url}" style="background-color:#2490ef;color:#ffffff;padding:10px 18px;'
		f'text-decoration:none;border-radius:6px;font-weight:600;display:inline-block;">{label}</a>'
		f"</p>"
	)


def _log_pms_email(
	*,
	mail_type: str,
	status: str,
	recipient_email: str | None = None,
	subject: str = "",
	reference_name: str = "",
	employee: str | None = None,
	appraisal_cycle: str | None = None,
	recipient_employee: str | None = None,
	email_queue: str | None = None,
	dedup_key: str | None = None,
	error_message: str | None = None,
):
	"""Persist a PMS Email Log record without ever breaking the caller workflow."""
	try:
		if not frappe.db.table_exists("PMS Email Log"):
			return
		emp_id = employee or recipient_employee or None
		emp_name = frappe.db.get_value("Employee", emp_id, "employee_name") if emp_id else None
		doc = frappe.get_doc(
			{
				"doctype": "PMS Email Log",
				"sent_on": now_datetime(),
				"employee": emp_id,
				"employee_name": emp_name,
				"appraisal": reference_name or None,
				"appraisal_cycle": appraisal_cycle or None,
				"mail_type": mail_type or "PMS Notification",
				"recipient_employee": recipient_employee or None,
				"recipient_email": recipient_email or "",
				"subject": (subject or "")[:140],
				"status": status,
				"email_queue": email_queue or None,
				"dedup_key": dedup_key or None,
				"error_message": (error_message or "")[:500] if error_message else None,
			}
		)
		doc.insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(frappe.get_traceback(), f"PMS Email Log Insert Failed ({reference_name or mail_type})")


def _find_latest_email_queue(reference_name: str, recipient: str, subject: str) -> str | None:
	try:
		if reference_name:
			eq = frappe.db.get_value(
				"Email Queue",
				{"reference_doctype": "Appraisal", "reference_name": reference_name},
				"name",
				order_by="creation desc",
			)
			if eq:
				return eq
		if recipient:
			res = frappe.db.sql(
				"""
				SELECT eq.name
				FROM `tabEmail Queue` eq
				INNER JOIN `tabEmail Queue Recipient` eqr ON eqr.parent = eq.name
				WHERE eqr.recipient = %s
				ORDER BY eq.creation DESC
				LIMIT 1
				""",
				(recipient,),
			)
			if res:
				return res[0][0]
	except Exception:
		return None
	return None


def _send_pms_mail(
	recipient: str | None,
	subject: str,
	body_html: str,
	reference_name: str = "",
	*,
	mail_type: str = "PMS Notification",
	employee: str | None = None,
	appraisal_cycle: str | None = None,
	recipient_employee: str | None = None,
	dedup_key: str | None = None,
) -> bool:
	if not recipient:
		_log_pms_email(
			mail_type=mail_type,
			status="Skipped - No Email",
			recipient_email="",
			subject=subject,
			reference_name=reference_name,
			employee=employee,
			appraisal_cycle=appraisal_cycle,
			recipient_employee=recipient_employee,
			dedup_key=dedup_key,
			error_message="No email address configured on Employee record.",
		)
		return False
	try:
		kwargs = {
			"recipients": [recipient],
			"sender": get_hr_sender(),
			"subject": subject,
			"message": body_html,
			"delayed": True,
		}
		if reference_name:
			kwargs["reference_doctype"] = "Appraisal"
			kwargs["reference_name"] = reference_name
		frappe.sendmail(**kwargs)
		eq_name = _find_latest_email_queue(reference_name, recipient, subject)
		_log_pms_email(
			mail_type=mail_type,
			status="Queued",
			recipient_email=recipient,
			subject=subject,
			reference_name=reference_name,
			employee=employee,
			appraisal_cycle=appraisal_cycle,
			recipient_employee=recipient_employee,
			email_queue=eq_name,
			dedup_key=dedup_key,
		)
		return True
	except Exception as exc:
		frappe.log_error(frappe.get_traceback(), f"Aionion HR PMS Email Failed ({reference_name or 'Summary'})")
		_log_pms_email(
			mail_type=mail_type,
			status="Failed",
			recipient_email=recipient,
			subject=subject,
			reference_name=reference_name,
			employee=employee,
			appraisal_cycle=appraisal_cycle,
			recipient_employee=recipient_employee,
			dedup_key=dedup_key,
			error_message=str(exc),
		)
		return False


def _resolve_next_goal_setting_cta(appraisal) -> tuple[str, str]:
	"""Return (url, button_label) for setting next-appraisal goals from Screen 8 Result Email."""
	open_next_apr = frappe.db.get_value(
		"Appraisal",
		{
			"employee": appraisal.employee,
			"appraisal_cycle": ["!=", appraisal.appraisal_cycle],
			"custom_pms_enabled": 1,
			"custom_pms_stage": ["in", ["Goal Setting", "Goal Rejected"]],
			"docstatus": ["!=", 2],
		},
		"name",
		order_by="creation desc",
	)
	if open_next_apr:
		return _get_pms_screen_url(open_next_apr), "Set Goals for Next Appraisal"

	# Next cycle not launched yet -> prepare/reset PMS Goal Draft for this employee
	if frappe.db.exists("PMS Goal Draft", appraisal.employee):
		draft = frappe.get_doc("PMS Goal Draft", appraisal.employee)
		if draft.status == "Imported":
			draft.set("custom_pms_kpis", [])
			draft.status = "Draft"
		draft.source_appraisal_cycle = appraisal.appraisal_cycle
		draft.save(ignore_permissions=True)
	else:
		draft = frappe.get_doc(
			{
				"doctype": "PMS Goal Draft",
				"employee": appraisal.employee,
				"source_appraisal_cycle": appraisal.appraisal_cycle,
				"status": "Draft",
			}
		)
		draft.insert(ignore_permissions=True)

	return get_url_to_form("PMS Goal Draft", draft.name), "Draft Goals for Next Appraisal"


def _get_pms_screen_url(appraisal_name: str) -> str:
	return f"{frappe.utils.get_url()}/desk/pms-appraisal?appraisal={frappe.utils.quote(appraisal_name)}"


def _daily_dedup_key(key: str) -> str:
	return f"{today()}:{key}"


def _daily_mail_already_sent(key: str) -> bool:
	dkey = _daily_dedup_key(key)
	cache_key = f"pms_mail_sent:{dkey}"
	if frappe.cache.get_value(cache_key):
		return True
	try:
		if frappe.db.table_exists("PMS Email Log") and frappe.db.exists(
			"PMS Email Log",
			{"dedup_key": dkey, "status": ["in", ["Queued", "Sent"]]},
		):
			frappe.cache.set_value(cache_key, 1, expires_in_sec=86400)
			return True
	except Exception:
		pass
	return False


def _mark_daily_mail_sent(key: str):
	cache_key = f"pms_mail_sent:{_daily_dedup_key(key)}"
	frappe.cache.set_value(cache_key, 1, expires_in_sec=86400)


def send_cycle_launch_email(appraisal, cycle) -> bool:
	recipient = _get_employee_email(appraisal.employee)
	url = _get_pms_screen_url(appraisal.name)
	deadline = cycle.get("custom_goal_setting_deadline") or cycle.end_date
	body = f"""
		<p>Hi {frappe.utils.escape_html(appraisal.employee_name or appraisal.employee)},</p>
		<p>The Aionion HR Performance Management Cycle <b>{frappe.utils.escape_html(cycle.name)}</b>
		({cycle.start_date} to {cycle.end_date}) is now open.</p>
		<p>Please discuss your targets with your Appraiser and submit your Goals, KPIs, and Weightages
		on or before <b>{deadline}</b>.</p>
		{_build_button_html(url, "Open PMS Goal Setting")}
	"""
	return _send_pms_mail(
		recipient,
		_("Aionion HR PMS Cycle Launched: {0} — Set Your Goals").format(cycle.name),
		body,
		appraisal.name,
		mail_type="Cycle Launch",
		employee=appraisal.employee,
		appraisal_cycle=cycle.name,
		recipient_employee=appraisal.employee,
	)


def send_goals_submitted_email(appraisal) -> bool:
	recipient = _get_employee_email(appraisal.custom_first_reporting)
	url = _get_pms_screen_url(appraisal.name)
	deadline = get_effective_stage_deadline(appraisal, "Pending Goal Approval")
	body = f"""
		<p>Hi,</p>
		<p><b>{frappe.utils.escape_html(appraisal.employee_name or appraisal.employee)}</b> has submitted their
		Goal Setting form for cycle <b>{frappe.utils.escape_html(appraisal.appraisal_cycle)}</b> in Aionion HR.</p>
		<p>Please review and Approve or Reject the goals{f' by <b>{deadline}</b>' if deadline else ''}.</p>
		{_build_button_html(url, "Review Goal Setting Form")}
	"""
	return _send_pms_mail(
		recipient,
		_("Goal Setting Submitted for Approval: {0}").format(appraisal.employee_name or appraisal.employee),
		body,
		appraisal.name,
		mail_type="Goals Submitted",
		employee=appraisal.employee,
		appraisal_cycle=appraisal.appraisal_cycle,
		recipient_employee=appraisal.custom_first_reporting,
	)


def send_goals_rejected_email(appraisal, reason: str) -> bool:
	recipient = _get_employee_email(appraisal.employee)
	url = _get_pms_screen_url(appraisal.name)
	body = f"""
		<p>Hi {frappe.utils.escape_html(appraisal.employee_name or appraisal.employee)},</p>
		<p>Your Goal Setting request for cycle <b>{frappe.utils.escape_html(appraisal.appraisal_cycle)}</b>
		has been <b>Rejected</b> by your Appraiser.</p>
		<p><b>Appraiser Remarks:</b><br>{frappe.utils.escape_html(reason)}</p>
		<p>Please rectify your goals and resubmit the form.</p>
		{_build_button_html(url, "Edit & Resubmit Goals")}
	"""
	return _send_pms_mail(
		recipient,
		_("Goal Setting Rejected — Action Required ({0})").format(appraisal.appraisal_cycle),
		body,
		appraisal.name,
		mail_type="Goals Rejected",
		employee=appraisal.employee,
		appraisal_cycle=appraisal.appraisal_cycle,
		recipient_employee=appraisal.employee,
	)


def send_goals_approved_email(appraisal) -> bool:
	recipient = _get_employee_email(appraisal.employee)
	url = _get_pms_screen_url(appraisal.name)
	deadline = get_effective_stage_deadline(appraisal, "Self Rating")
	body = f"""
		<p>Hi {frappe.utils.escape_html(appraisal.employee_name or appraisal.employee)},</p>
		<p>Your Goal Setting form for cycle <b>{frappe.utils.escape_html(appraisal.appraisal_cycle)}</b>
		has been <b>Approved</b> and your targets are now locked in Aionion HR.</p>
		<p>Please proceed to complete your <b>Self-Rating & Learning</b> section
		{f'on or before <b>{deadline}</b>' if deadline else ''}.</p>
		{_build_button_html(url, "Open Self-Rating Form")}
	"""
	return _send_pms_mail(
		recipient,
		_("Goal Setting Approved — Complete Self-Rating ({0})").format(appraisal.appraisal_cycle),
		body,
		appraisal.name,
		mail_type="Goals Approved",
		employee=appraisal.employee,
		appraisal_cycle=appraisal.appraisal_cycle,
		recipient_employee=appraisal.employee,
	)


def send_self_rating_submitted_email(appraisal) -> bool:
	recipient = _get_employee_email(appraisal.custom_first_reporting)
	url = _get_pms_screen_url(appraisal.name)
	deadline = get_effective_stage_deadline(appraisal, "Pending Review 1")
	body = f"""
		<p>Hi,</p>
		<p><b>{frappe.utils.escape_html(appraisal.employee_name or appraisal.employee)}</b> has completed their
		Self-Rating & Learning submission for cycle <b>{frappe.utils.escape_html(appraisal.appraisal_cycle)}</b>.</p>
		<p>Please complete the <b>Appraiser Review</b>{f' by <b>{deadline}</b>' if deadline else ''}.</p>
		{_build_button_html(url, "Open Appraiser Review")}
	"""
	return _send_pms_mail(
		recipient,
		_("Self-Rating Completed — Pending Appraiser Review: {0}").format(appraisal.employee_name or appraisal.employee),
		body,
		appraisal.name,
		mail_type="Self-Rating Submitted",
		employee=appraisal.employee,
		appraisal_cycle=appraisal.appraisal_cycle,
		recipient_employee=appraisal.custom_first_reporting,
	)


def send_review_1_submitted_email(appraisal) -> bool:
	recipient = _get_employee_email(appraisal.custom_second_reporting)
	url = _get_pms_screen_url(appraisal.name)
	deadline = get_effective_stage_deadline(appraisal, "Pending Review 2")
	body = f"""
		<p>Hi,</p>
		<p>The Appraiser Review has been completed for
		<b>{frappe.utils.escape_html(appraisal.employee_name or appraisal.employee)}</b>
		(Cycle: <b>{frappe.utils.escape_html(appraisal.appraisal_cycle)}</b>).</p>
		<p>Kindly complete the <b>Reviewer Review</b>{f' by <b>{deadline}</b>' if deadline else ''}.</p>
		{_build_button_html(url, "Open Reviewer Review")}
	"""
	return _send_pms_mail(
		recipient,
		_("Appraiser Review Completed — Kindly Complete Reviewer Review: {0}").format(
			appraisal.employee_name or appraisal.employee
		),
		body,
		appraisal.name,
		mail_type="Appraiser Review Submitted",
		employee=appraisal.employee,
		appraisal_cycle=appraisal.appraisal_cycle,
		recipient_employee=appraisal.custom_second_reporting,
	)


def send_review_2_sent_back_email(appraisal, reason: str) -> bool:
	recipient = _get_employee_email(appraisal.custom_first_reporting)
	url = _get_pms_screen_url(appraisal.name)
	body = f"""
		<p>Hi,</p>
		<p>The Reviewer Review for <b>{frappe.utils.escape_html(appraisal.employee_name or appraisal.employee)}</b>
		has been sent back by the Reviewer for revision.</p>
		<p><b>Reviewer Remarks:</b><br>{frappe.utils.escape_html(reason)}</p>
		{_build_button_html(url, "Revise Appraiser Review")}
	"""
	return _send_pms_mail(
		recipient,
		_("Appraiser Review Sent Back for Revision: {0}").format(appraisal.employee_name or appraisal.employee),
		body,
		appraisal.name,
		mail_type="Reviewer Sent Back",
		employee=appraisal.employee,
		appraisal_cycle=appraisal.appraisal_cycle,
		recipient_employee=appraisal.custom_first_reporting,
	)


def send_calibration_ready_email(appraisal) -> bool:
	recipient = _get_employee_email(appraisal.custom_leadership_approver)
	url = _get_pms_screen_url(appraisal.name)
	body = f"""
		<p>Hi,</p>
		<p>Reviews are complete for <b>{frappe.utils.escape_html(appraisal.employee_name or appraisal.employee)}</b>
		(Cycle: <b>{frappe.utils.escape_html(appraisal.appraisal_cycle)}</b>).</p>
		<p>The appraisal is now in <b>Final Calibration</b>. You may review or calibrate the final score
		before the editing deadline.</p>
		{_build_button_html(url, "Open Appraisal Summary")}
	"""
	return _send_pms_mail(
		recipient,
		_("Ready for Final Calibration: {0}").format(appraisal.employee_name or appraisal.employee),
		body,
		appraisal.name,
		mail_type="Final Calibration Ready",
		employee=appraisal.employee,
		appraisal_cycle=appraisal.appraisal_cycle,
		recipient_employee=appraisal.custom_leadership_approver,
	)


def send_final_result_email(appraisal) -> bool:
	recipient = _get_employee_email(appraisal.employee)
	result_url = _get_pms_screen_url(appraisal.name)
	next_goal_url, next_goal_label = _resolve_next_goal_setting_cta(appraisal)

	final_score = flt(appraisal.get("custom_final_kra_score"), 2)
	final_grade = appraisal.get("custom_final_grade") or "-"

	promo_html = ""
	if appraisal.get("custom_ready_for_promotion") == "Yes" and appraisal.get("custom_reviewer_promotion_approval") == "Approved":
		promo_html = (
			f"<p><b>Promotion Recommendation:</b> Approved for "
			f"<b>{frappe.utils.escape_html(appraisal.get('custom_requested_promotion_role') or '')}</b></p>"
		)

	body = f"""
		<p>Hi {frappe.utils.escape_html(appraisal.employee_name or appraisal.employee)},</p>
		<p>Your final performance results for cycle <b>{frappe.utils.escape_html(appraisal.appraisal_cycle)}</b>
		in Aionion HR are now available:</p>
		<table border="1" cellpadding="8" cellspacing="0" style="border-collapse:collapse;">
			<tr><td><b>Final Rating (Out of 5)</b></td><td><b>{final_score}</b></td></tr>
			<tr><td><b>Performance Grade</b></td><td><b>{frappe.utils.escape_html(final_grade)}</b></td></tr>
		</table>
		{promo_html}
		{_build_button_html(result_url, "View Final Performance Result")}
		<p>Please begin preparing your goals for the upcoming appraisal cycle:</p>
		{_build_button_html(next_goal_url, next_goal_label)}
	"""
	return _send_pms_mail(
		recipient,
		_("Aionion HR Final Performance Results: {0} (Grade {1})").format(appraisal.appraisal_cycle, final_grade),
		body,
		appraisal.name,
		mail_type="Final Result",
		employee=appraisal.employee,
		appraisal_cycle=appraisal.appraisal_cycle,
		recipient_employee=appraisal.employee,
	)


def _stage_display_label(stage: str) -> str:
	if stage == "Pending Review 1":
		return "Appraiser Review"
	if stage == "Pending Review 2":
		return "Reviewer Review"
	return stage


def send_pms_daily_reminders_and_results():
	"""Daily scheduler: reminders, exactly-once stage expiry alerts, 2-level escalations, and Screen 8 dispatch."""
	current_date = getdate(today())
	active_cycles = frappe.get_all(
		"Appraisal Cycle",
		filters={"status": "In Progress", "custom_pms_enabled": 1},
		fields=[
			"name",
			"custom_escalation_days",
			"custom_final_results_email_date",
		],
	)

	second_level_escalations = defaultdict(list)

	for cycle in active_cycles:
		esc_days = cint(cycle.custom_escalation_days) or 3
		appraisals = frappe.get_all(
			"Appraisal",
			filters={"appraisal_cycle": cycle.name, "docstatus": ["!=", 2]},
			fields=[
				"name",
				"employee",
				"employee_name",
				"appraisal_cycle",
				"custom_pms_stage",
				"custom_first_reporting",
				"custom_second_reporting",
				"custom_leadership_approver",
				"custom_result_email_sent",
				"custom_expiry_notified_stage",
				"custom_ext_goal_setting_deadline",
				"custom_ext_goal_approval_deadline",
				"custom_ext_self_rating_deadline",
				"custom_ext_review_1_deadline",
				"custom_ext_review_2_deadline",
				"custom_ext_final_report_edit_deadline",
			],
		)

		for row in appraisals:
			stage = row.custom_pms_stage
			if stage == "Completed":
				continue
			stage_lbl = _stage_display_label(stage)

			if stage == "Final Calibration":
				edit_deadline = get_effective_stage_deadline(row, stage)
				if (
					edit_deadline
					and (current_date - edit_deadline).days >= 1
					and row.custom_expiry_notified_stage != stage
					and row.custom_leadership_approver
				):
					url = _get_pms_screen_url(row.name)
					sent = _send_pms_mail(
						_get_employee_email(row.custom_leadership_approver),
						_("PMS Stage Expired: Final Report Editing ({0})").format(row.employee_name),
						f"<p>The <b>Final Report Editing</b> window for "
						f"<b>{frappe.utils.escape_html(row.employee_name)}</b> expired on "
						f"<b>{edit_deadline}</b>. Access is now locked unless extended by HR Admin.</p>"
						f"{_build_button_html(url, 'View Appraisal')}",
						row.name,
						mail_type="Stage Expired",
						employee=row.employee,
						appraisal_cycle=row.appraisal_cycle,
						recipient_employee=row.custom_leadership_approver,
					)
					if sent:
						frappe.db.set_value("Appraisal", row.name, "custom_expiry_notified_stage", stage, update_modified=False)

				# Auto-dispatch Screen 8 final results on or after configured date
				if (
					cycle.custom_final_results_email_date
					and current_date >= getdate(cycle.custom_final_results_email_date)
					and not cint(row.custom_result_email_sent)
				):
					doc = frappe.get_doc("Appraisal", row.name)
					if send_final_result_email(doc):
						doc.db_set("custom_pms_stage", "Completed", update_modified=False)
						doc.db_set("custom_result_email_sent", 1, update_modified=False)
				continue

			deadline = get_effective_stage_deadline(row, stage)
			if not deadline:
				continue

			days_overdue = (current_date - deadline).days
			url = _get_pms_screen_url(row.name)

			if stage in ("Goal Setting", "Goal Rejected", "Self Rating"):
				actor_emp = row.employee
			elif stage in ("Pending Goal Approval", "Pending Review 1"):
				actor_emp = row.custom_first_reporting
			elif stage == "Pending Review 2":
				actor_emp = row.custom_second_reporting
			else:
				actor_emp = None

			# Exactly-once Stage Expiry Notification to concerned user(s)
			if days_overdue >= 1 and row.custom_expiry_notified_stage != stage and actor_emp:
				sent = _send_pms_mail(
					_get_employee_email(actor_emp),
					_("PMS Stage Expired: {0} Window Closed ({1})").format(stage_lbl, row.employee_name),
					f"<p>The submission deadline (<b>{deadline}</b>) for stage <b>{stage_lbl}</b> "
					f"of <b>{frappe.utils.escape_html(row.employee_name)}</b> has expired. "
					f"The form is now read-only. Please contact HR Admin if an extension is required.</p>"
					f"{_build_button_html(url, 'View PMS Form')}",
					row.name,
					mail_type="Stage Expired",
					employee=row.employee,
					appraisal_cycle=row.appraisal_cycle,
					recipient_employee=actor_emp,
				)
				if actor_emp != row.employee:
					_send_pms_mail(
						_get_employee_email(row.employee),
						_("PMS Stage Expired: {0} Window Closed").format(stage_lbl),
						f"<p>Your appraisal stage <b>{stage_lbl}</b> expired on <b>{deadline}</b> "
						f"while pending action. Please contact HR Admin if an extension is required.</p>"
						f"{_build_button_html(url, 'View Appraisal')}",
						row.name,
						mail_type="Stage Expired",
						employee=row.employee,
						appraisal_cycle=row.appraisal_cycle,
						recipient_employee=row.employee,
					)
				if sent:
					frappe.db.set_value("Appraisal", row.name, "custom_expiry_notified_stage", stage, update_modified=False)

			# Daily reminder before expiry (up to 3 days before deadline, deduplicated per day)
			if -3 <= days_overdue <= 0 and actor_emp:
				rem_key = f"rem:{row.name}:{stage}"
				if not _daily_mail_already_sent(rem_key):
					if _send_pms_mail(
						_get_employee_email(actor_emp),
						_("PMS Reminder ({0}): Action Pending for {1}").format(stage_lbl, row.employee_name),
						f"<p>Stage <b>{stage_lbl}</b> for <b>{frappe.utils.escape_html(row.employee_name)}</b> "
						f"has deadline <b>{deadline}</b>.</p>{_build_button_html(url, 'Open PMS Form')}",
						row.name,
						mail_type="Stage Reminder",
						employee=row.employee,
						appraisal_cycle=row.appraisal_cycle,
						recipient_employee=actor_emp,
						dedup_key=_daily_dedup_key(rem_key),
					):
						_mark_daily_mail_sent(rem_key)

			# Level 1 escalation & Level 2 summary — strictly upward by stage, capped at 5 days, deduplicated per day
			if esc_days <= days_overdue <= esc_days + 5:
				level1_target = None
				level2_target = None

				if stage in ("Goal Setting", "Goal Rejected", "Self Rating"):
					level1_target = row.custom_first_reporting
					level2_target = row.custom_second_reporting
				elif stage in ("Pending Goal Approval", "Pending Review 1"):
					level1_target = row.custom_second_reporting or row.custom_leadership_approver
					if (
						row.custom_leadership_approver
						and row.custom_leadership_approver != level1_target
						and row.custom_leadership_approver != actor_emp
					):
						level2_target = row.custom_leadership_approver
				elif stage == "Pending Review 2":
					if (
						row.custom_leadership_approver
						and row.custom_leadership_approver != row.custom_second_reporting
					):
						level1_target = row.custom_leadership_approver

				if level1_target and level1_target != actor_emp:
					esc_key = f"esc1:{row.name}:{stage}"
					if not _daily_mail_already_sent(esc_key):
						if _send_pms_mail(
							_get_employee_email(level1_target),
							_("PMS Escalation (Level 1): {0} Overdue in {1}").format(row.employee_name, stage_lbl),
							f"<p><b>{frappe.utils.escape_html(row.employee_name)}</b> is {days_overdue} day(s) "
							f"overdue in stage <b>{stage_lbl}</b> (Deadline: {deadline}).</p>"
							f"{_build_button_html(url, 'View Appraisal')}",
							row.name,
							mail_type="Escalation Level 1",
							employee=row.employee,
							appraisal_cycle=row.appraisal_cycle,
							recipient_employee=level1_target,
							dedup_key=_daily_dedup_key(esc_key),
						):
							_mark_daily_mail_sent(esc_key)
				if level2_target and level2_target != actor_emp:
					esc2_key = f"esc2:{row.name}:{stage}"
					if not _daily_mail_already_sent(esc2_key):
						second_level_escalations[level2_target].append(
							(
								esc2_key,
								row.appraisal_cycle,
								row.name,
								row.employee,
								f"<li><b>{frappe.utils.escape_html(row.employee_name)}</b> — {stage_lbl} "
								f"(Deadline: {deadline}, {days_overdue}d overdue) "
								f"<a href='{url}'>Open</a></li>",
							)
						)

		# Mark cycle dispatched if all non-cancelled appraisals have sent Screen 8 results
		if cycle.custom_final_results_email_date and current_date >= getdate(cycle.custom_final_results_email_date):
			total_apr = frappe.db.count(
				"Appraisal",
				{"appraisal_cycle": cycle.name, "docstatus": ["!=", 2]},
			)
			remaining = frappe.db.count(
				"Appraisal",
				{"appraisal_cycle": cycle.name, "docstatus": ["!=", 2], "custom_result_email_sent": 0},
			)
			if total_apr > 0 and remaining == 0:
				frappe.db.set_value("Appraisal Cycle", cycle.name, "custom_results_dispatched", 1, update_modified=False)

	# Send consolidated Level 2 summary list per Reviewer / Leadership
	for reviewer_emp, entries in second_level_escalations.items():
		items_html = [item for _key, _cyc, _apr, _emp, item in entries]
		first_cyc = entries[0][1] if entries else None
		if _send_pms_mail(
			_get_employee_email(reviewer_emp),
			_("PMS Escalation Summary (Level 2): {0} Pending Appraisal(s)").format(len(items_html)),
			f"<p>The following PMS appraisals in your reporting chain are overdue:</p><ul>{''.join(items_html)}</ul>",
			mail_type="Escalation Level 2",
			employee=reviewer_emp,
			appraisal_cycle=first_cyc,
			recipient_employee=reviewer_emp,
		):
			for esc2_key, _cyc, _apr, _emp, _item in entries:
				_mark_daily_mail_sent(esc2_key)
