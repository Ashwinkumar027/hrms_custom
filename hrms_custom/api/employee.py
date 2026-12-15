import frappe
from frappe.utils import now, get_url, add_months, today, getdate
import urllib.parse
import hashlib
from hrms_custom.utils.email_utils import get_hr_sender


@frappe.whitelist()
def send_preoffer_form(job_applicant):
    doc = frappe.get_doc("Job Applicant", job_applicant)

    if not doc.email_id:
        frappe.throw("No email address found for this applicant!")

    # Get HR Manager emails for CC
    hr_manager_users = frappe.get_all(
        "Has Role",
        filters={"role": "HR Manager", "parenttype": "User"},
        fields=["parent"]
    )
    hr_manager_emails = []
    for u in hr_manager_users:
        email = frappe.db.get_value("User", u.parent, "email")
        if email:
            hr_manager_emails.append(email)

    params = urllib.parse.urlencode({
        "applicant_name": doc.applicant_name or "",
        "email_id": doc.email_id or "",
        "phone": doc.phone_number or "",
        "custom_original_applicant_id": doc.name,
        "job_title": doc.job_title or ""
    })

    company = doc.get('company') or "Our Company"
    form_url = get_url("/candidate-pre-offer/new?" + params)
    subject = "Action Required: Pre-Offer Form - " + company

    message = (
        "<div style='font-family:Arial,sans-serif;max-width:600px;margin:0 auto;'>"
        "<div style='background:#1B4F8A;padding:20px;text-align:center;'>"
        "<h2 style='color:white;margin:0;'>Pre-Offer Form</h2>"
        "<p style='color:#cce0ff;margin:5px 0;'>" + company + "</p>"
        "</div>"
        "<div style='padding:30px;background:#f9f9f9;'>"
        "<p>Dear <b>" + (doc.applicant_name or "Candidate") + "</b>,</p>"
        "<p>Congratulations! You have successfully cleared the interview process at "
        "<b>" + company + "</b>.</p>"
        "<p>As the next step towards your offer letter, please fill in the "
        "<b>Pre-Offer Form</b> with your personal details, KYC information, "
        "CTC expectations, and upload all required documents.</p>"
        "<p style='margin:25px 0;text-align:center;'>"
        "<a href='" + form_url + "' style='background:#1B4F8A;color:white;"
        "padding:14px 28px;text-decoration:none;border-radius:4px;"
        "font-weight:bold;font-size:16px;'>Fill Pre-Offer Form</a>"
        "</p>"
        "<p><b>Documents Required:</b></p>"
        "<ul>"
        "<li>Aadhar Card</li>"
        "<li>PAN Card</li>"
        "<li>Bank Passbook / Cancelled Cheque</li>"
        "<li>10th &amp; 12th Marksheet</li>"
        "<li>Degree Certificate</li>"
        "<li>Experience Certificate (if applicable)</li>"
        "<li>Last Salary Slip (if applicable)</li>"
        "<li>Resume / CV</li>"
        "</ul>"
        "<p>Please complete the form at the earliest to proceed with your offer letter.</p>"
        "<p>For any queries contact HR.</p>"
        "<p>Warm Regards,<br><b>HR Team</b><br>" + company + "</p>"
        "</div>"
        "<div style='background:#1B4F8A;padding:10px;text-align:center;'>"
        "<p style='color:#cce0ff;margin:0;font-size:12px;'>"
        "" + company + " HRMS</p>"
        "</div>"
        "</div>"
    )

    frappe.sendmail(
        recipients=[doc.email_id],
        sender=get_hr_sender(),
        subject=subject,
        message=message,
        cc=hr_manager_emails,
        reference_doctype="Job Applicant",
        reference_name=doc.name,
    )

    frappe.db.set_value("Job Applicant", doc.name, {
        "custom_preoffer_form_sent": 1,
        "custom_preoffer_sent_on": now(),
        "custom_preoffer_sent_by": frappe.session.user
    })

    frappe.db.commit()
    return {"success": True, "message": "Pre-Offer Form sent successfully!"}


@frappe.whitelist()
def send_offer_letter(job_offer):
    doc = frappe.get_doc("Job Offer", job_offer)

    candidate_email = frappe.db.get_value("Job Applicant", doc.job_applicant, "email_id")
    candidate_name = frappe.db.get_value("Job Applicant", doc.job_applicant, "applicant_name")

    if not candidate_email:
        frappe.throw("No email found for this candidate!")

    # Get HR Manager emails for CC
    hr_manager_users = frappe.get_all(
        "Has Role",
        filters={"role": "HR Manager", "parenttype": "User"},
        fields=["parent"]
    )
    hr_manager_emails = []
    for u in hr_manager_users:
        email = frappe.db.get_value("User", u.parent, "email")
        if email:
            hr_manager_emails.append(email)

    token = hashlib.md5(
        (doc.name + candidate_email + "aionion_secret_2026").encode()
    ).hexdigest()

    frappe.db.set_value("Job Offer", doc.name, {
        "custom_offer_token": token,
        "custom_offer_sent": 1,
        "custom_offer_sent_on": now(),
        "custom_offer_sent_by": frappe.session.user,
        "custom_offer_response": "Awaiting Response"
    })
    frappe.db.commit()

    base_url = get_url()
    accept_url = (
        base_url
        + "/api/method/hrms_custom.api.respond_to_offer?token="
        + token + "&response=Accepted&offer=" + doc.name
    )
    reject_url = (
        base_url
        + "/api/method/hrms_custom.api.respond_to_offer?token="
        + token + "&response=Rejected&offer=" + doc.name
    )

    COMPANY_PRINT_MAP = {
        "Aionion Insurance Marketing Private Limited": "Aionion Insurance Marketing Private Limited",
        "Quanticus Software Solutions Private Limited": "Quanticus Software Solutions Private Limited",
        "Aionion Businesses and Management Services LLC": "Aionion Businesses and Management Services LLC",
        "Aionion Businesses and Management Services LLP": "Aionion Businesses and Management Services LLP",
        "Corona Creative Solutions Private Limited": "Corona Creative Solutions Private Limited",
        "Aionion Capital Market Services Private Limited": "Aionion Capital Market Services Private Limited",
        "Anshul A Gupta & Associates": "Anshul A Gupta & Associates",
    }

    attachments = []
    print_format = COMPANY_PRINT_MAP.get(doc.get('company'))

    if print_format:
        try:
            pdf_content = frappe.get_print(
                "Job Offer", doc.name,
                print_format=print_format, as_pdf=True
            )
            attachments = [{
                "fname": "Offer_Letter_"
                + (candidate_name or "Candidate").replace(" ", "_") + ".pdf",
                "fcontent": pdf_content
            }]
        except Exception as e:
            frappe.log_error(str(e), "Offer Letter PDF Error")
    else:
        frappe.log_error(
            "No print format found for company: " + (doc.get('company') or ""),
            "Offer Letter PDF Error"
        )

    message = (
        "<div style='font-family:Arial,sans-serif;max-width:650px;margin:0 auto;'>"
        "<div style='background:#1B4F8A;padding:25px;text-align:center;'>"
        "<h2 style='color:white;margin:0;'>Offer Letter</h2>"
        "<p style='color:#cce0ff;margin:5px 0;'>" + (doc.get('company') or "") + "</p>"
        "</div>"
        "<div style='padding:30px;background:#f9f9f9;'>"
        "<p>Dear <b>" + (candidate_name or "Candidate") + "</b>,</p>"
        "<p>Congratulations! We are delighted to inform you that you have been "
        "selected for the position of "
        "<b>" + (doc.designation or "") + "</b> at <b>" + (doc.get('company') or "") + "</b>.</p>"
        "<p>Please find your offer letter attached to this email.</p>"
        "<p>Kindly respond within <b>48 hours</b> by clicking one of the buttons below:</p>"
        "<div style='text-align:center;margin:30px 0;'>"
        "<a href='" + accept_url + "' style='background:#0F6E56;color:white;"
        "padding:14px 30px;text-decoration:none;border-radius:4px;"
        "font-weight:bold;font-size:16px;margin-right:15px;'>✓ Accept Offer</a>"
        "&nbsp;&nbsp;&nbsp;"
        "<a href='" + reject_url + "' style='background:#A32D2D;color:white;"
        "padding:14px 30px;text-decoration:none;border-radius:4px;"
        "font-weight:bold;font-size:16px;'>✗ Decline Offer</a>"
        "</div>"
        "<p style='color:#666;font-size:13px;'>Please be advised that the offer "
        "will be deemed revoked if we do not receive your acceptance within 48 hours.</p>"
        "<p>We look forward to welcoming you to our team!</p>"
        "<p>Warm Regards,<br><b>HR Department</b><br>" + (doc.get('company') or "") + "</p>"
        "</div>"
        "<div style='background:#1B4F8A;padding:10px;text-align:center;'>"
        "<p style='color:#cce0ff;margin:0;font-size:11px;'>"
        "CONFIDENTIAL: This email is intended solely for the named recipient.</p>"
        "</div>"
        "</div>"
    )

    frappe.sendmail(
        recipients=[candidate_email],
        sender=get_hr_sender(),
        subject="Offer Letter - " + (doc.designation or "") + " - " + (doc.get('company') or ""),
        message=message,
        attachments=attachments,
        cc=hr_manager_emails,
        reference_doctype="Job Offer",
        reference_name=doc.name,
    )

    return {
        "success": True,
        "message": "Offer Letter sent to " + (candidate_name or candidate_email)
    }


@frappe.whitelist(allow_guest=True)
def respond_to_offer(token, response, offer):
    job_offer = frappe.get_doc("Job Offer", offer)
    candidate_email = frappe.db.get_value(
        "Job Applicant", job_offer.job_applicant, "email_id"
    )

    expected_token = hashlib.md5(
        (offer + candidate_email + "aionion_secret_2026").encode()
    ).hexdigest()

    if token != expected_token:
        frappe.respond_as_web_page(
            title="Invalid Link",
            html="""
            <div style="text-align:center;padding:60px;font-family:Arial;">
                <h2 style="color:#A32D2D;">Invalid or Expired Link</h2>
                <p>This link is no longer valid. Please contact HR for assistance.</p>
            </div>
            """
        )
        return

    if job_offer.custom_offer_response in ["Accepted", "Rejected"]:
        frappe.respond_as_web_page(
            title="Already Responded",
            html=f"""
            <div style="text-align:center;padding:60px;font-family:Arial;">
                <h2>You have already responded to this offer.</h2>
                <p>Response: <strong>{job_offer.custom_offer_response}</strong></p>
            </div>
            """
        )
        return

    frappe.db.set_value("Job Offer", offer, {
        "custom_offer_response": response,
        "custom_offer_responded_on": now(),
        "status": response
    })
    frappe.db.commit()

    hr_manager_users = frappe.get_all("Has Role",
        filters={"role": "HR Manager", "parenttype": "User"},
        fields=["parent"])
    hr_manager_emails = []
    for u in hr_manager_users:
        email = frappe.db.get_value("User", u.parent, "email")
        if email:
            hr_manager_emails.append(email)

    candidate_name = frappe.db.get_value(
        "Job Applicant", job_offer.job_applicant, "applicant_name"
    )

    if hr_manager_emails:
        color = "#0F6E56" if response == "Accepted" else "#A32D2D"
        try:
            frappe.sendmail(
                recipients=hr_manager_emails,
                sender=get_hr_sender(),
                subject="Offer " + response + " - " + (candidate_name or offer),
                reference_doctype="Job Offer",
                reference_name=offer,
                message=(
                    "<div style='font-family:Arial;padding:20px;'>"
                    "<h2 style='color:" + color + ";'>Offer " + response + "!</h2>"
                    "<p>Candidate <b>" + (candidate_name or "") + "</b> has "
                    "<b style='color:" + color + ";'>" + response + "</b> the offer.</p>"
                    "<p><b>Position:</b> " + (job_offer.designation or "") + "</p>"
                    "<p><b>Response Time:</b> " + now() + "</p>"
                    "</div>"
                ),
            )
        except Exception as e:
            frappe.log_error(str(e), "Offer Response Notification Error")
    else:
        frappe.log_error("No HR Manager emails found to notify", "Offer Response Notification Error")

    if response == "Accepted":
        frappe.respond_as_web_page(
            title="Offer Accepted",
            html=f"""
            <div style='font-family:Arial,sans-serif;text-align:center;padding:50px;
            max-width:500px;margin:0 auto;'>
            <div style='color:#0F6E56;font-size:60px;'>&#10003;</div>
            <h2 style='color:#0F6E56;'>Offer Accepted!</h2>
            <p>Thank you for accepting our offer, <strong>{candidate_name or ""}</strong>!</p>
            <p>Our HR team will contact you shortly with further details.</p>
            <p>We look forward to welcoming you to <strong>{job_offer.company or "our team"}</strong>!</p>
            </div>
            """
        )
    else:
        frappe.respond_as_web_page(
            title="Offer Declined",
            html=f"""
            <div style='font-family:Arial,sans-serif;text-align:center;padding:50px;
            max-width:500px;margin:0 auto;'>
            <div style='color:#A32D2D;font-size:60px;'>&#10007;</div>
            <h2 style='color:#A32D2D;'>Offer Declined</h2>
            <p>Thank you for letting us know, <strong>{candidate_name or ""}</strong>.</p>
            <p>We appreciate your time and wish you all the best.</p>
            </div>
            """
        )


import hmac
import hashlib
import time

@frappe.whitelist()
def get_probation_link(employee, action):
    expiry = int(time.time()) + (7 * 24 * 60 * 60)
    secret = frappe.conf.get("encryption_key") or frappe.conf.get("db_password") or frappe.local.site
    msg = f"{employee}:{action}:{expiry}".encode("utf-8")
    token = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    site_url = frappe.utils.get_url()
    # Route via standard whitelisted path
    return f"{site_url}/api/method/hrms_custom.api.employee.probation_action?employee={employee}&action={action}&expiry={expiry}&token={token}"

@frappe.whitelist(allow_guest=True)
def probation_action(employee, action, expiry=None, token=None):
    frappe.flags.in_probation_action = True
    if not all([employee, action, expiry, token]):
        frappe.throw("Invalid Request", frappe.PermissionError)
        
    secret = frappe.conf.get("encryption_key") or frappe.conf.get("db_password") or frappe.local.site
    msg = f"{employee}:{action}:{expiry}".encode("utf-8")
    expected_token = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    
    if not hmac.compare_digest(expected_token, token):
        frappe.throw("Invalid or forged token", frappe.PermissionError)
        
    if int(time.time()) > int(expiry):
        frappe.throw("This link has expired", frappe.PermissionError)
        
    # Prevent double-click race condition with row-level DB lock
    frappe.db.sql("SELECT name FROM `tabEmployee` WHERE name = %s FOR UPDATE", (employee,))
    emp = frappe.get_doc("Employee", employee)

    if not emp.custom_probation_notified:
        frappe.respond_as_web_page(
            title="Already Actioned",
            html="""
            <div style="text-align:center;padding:60px;font-family:Arial;">
                <h2 style="color:#6c757d;">This review was already actioned</h2>
                <p>A decision has already been recorded for this probation review.</p>
            </div>
            """,
            http_status_code=200,
        )
        return
    
    if not getattr(emp, "custom_probation_end_date", None):
        frappe.throw(f"Employee {employee} is not on probation or missing end date.")

    decision_key = f"probation_decision:{emp.name}:{emp.custom_probation_end_date}"
    if frappe.db.exists("Comment", {"reference_doctype": "Employee", "reference_name": emp.name,
                                    "comment_type": "Info", "content": decision_key}):
        frappe.respond_as_web_page(
            title="Already Actioned",
            html="""
            <div style="text-align:center;padding:60px;font-family:Arial;">
                <h2 style="color:#6c757d;">This review was already actioned</h2>
                <p>A decision has already been recorded for this probation review.</p>
            </div>
            """,
            http_status_code=200,
        )
        return
        
    if getattr(emp, "final_confirmation_date", None):
        frappe.respond_as_web_page(
            title="Already Confirmed",
            html="""
            <div style="text-align:center;padding:60px;font-family:Arial;">
                <h2 style="color:#6c757d;">This employee is already confirmed</h2>
                <p>A decision has already been recorded for this probation review.</p>
            </div>
            """,
            http_status_code=200,
        )
        return


    # 1. Resolve Manager details
    manager_email = None
    manager_name = "Manager"
    if emp.reports_to:
        manager = frappe.db.get_value(
            "Employee", emp.reports_to,
            ["company_email", "personal_email", "user_id", "employee_name"], as_dict=True
        )
        if manager:
            manager_email = manager.get("company_email") or manager.get("personal_email") or manager.get("user_id")
            manager_name = manager.get("employee_name") or "Manager"
            if manager_email and "@" not in manager_email:
                manager_email = frappe.db.get_value("User", manager_email, "email")

    # 2. CC only HR Manager
    hr_recipients = set()
    hr_users = frappe.db.sql("""
        SELECT DISTINCT u.email
        FROM `tabUser` u
        JOIN `tabHas Role` hr ON hr.parent = u.name
        WHERE hr.role = 'HR Manager'
          AND u.enabled = 1
          AND u.email != ''
          AND u.email NOT LIKE '%@gmail.com'
    """, as_dict=True)
    for r in hr_users:
        if r.get("email") and "@" in str(r["email"]):
            hr_recipients.add(r["email"].strip())

    # Fallback to official HR mailbox if no specific HR Manager found
    if not hr_recipients:
        hr_recipients.add("hr@aionioncapital.com")

    cc_hr_list = list(hr_recipients)

    # 3. Comprehensive Employee Email Resolution
    employee_email = None
    emp_candidates = [
        emp.get("company_email"),
        emp.get("personal_email"),
        emp.get("prefered_email")
    ]
    if emp.get("user_id"):
        emp_candidates.append(emp.get("user_id"))
        u_email = frappe.db.get_value("User", emp.get("user_id"), "email")
        if u_email:
            emp_candidates.append(u_email)

    for c in emp_candidates:
        if c and "@" in str(c).strip():
            employee_email = str(c).strip()
            break

    if action == "confirm":
        emp.final_confirmation_date = today()
        emp.custom_probation_notified = 0
        emp.custom_probation_status = "Confirmed"
        emp.save(ignore_permissions=True)
        emp.add_comment("Info", decision_key)
        frappe.db.commit()

        # Recipient: TO Employee, CC: Only HR Manager
        to_recipients = [employee_email] if employee_email else cc_hr_list
        cc_list = [em for em in cc_hr_list if em not in to_recipients]

        confirm_subject = f"Congratulations! Probation Completed & Confirmed - {emp.employee_name}"
        confirm_message = f"""
        <div style='font-family:Arial,sans-serif;max-width:650px;margin:0 auto;border:1px solid #e5e7eb;border-radius:8px;overflow:hidden;'>
            <div style='background:linear-gradient(135deg, #0f766e 0%, #047857 100%);padding:25px;text-align:center;'>
                <h2 style='color:#ffffff;margin:0;font-size:22px;letter-spacing:0.5px;'>🎉 Probation Confirmation Notice</h2>
            </div>
            <div style='padding:30px;background:#ffffff;line-height:1.6;color:#374151;'>
                <p style='font-size:15px;'>Dear <strong>{emp.employee_name}</strong>,</p>
                <p style='font-size:14px;'>
                    We are pleased to inform you that your probation period has been successfully completed. 
                    Management and your Reporting Manager have evaluated your performance and are delighted to confirm you as a <strong>Permanent Employee</strong> effective <strong>{today()}</strong>.
                </p>
                <div style='background:#f0fdf4;border-left:4px solid #16a34a;padding:15px;margin:20px 0;border-radius:4px;'>
                    <table style='width:100%;font-size:13.5px;color:#1e293b;'>
                        <tr><td style='padding:4px 0;width:35%;font-weight:600;'>Employee ID:</td><td>{emp.name}</td></tr>
                        <tr><td style='padding:4px 0;font-weight:600;'>Designation:</td><td>{emp.designation or 'N/A'}</td></tr>
                        <tr><td style='padding:4px 0;font-weight:600;'>Department:</td><td>{emp.department or 'N/A'}</td></tr>
                        <tr><td style='padding:4px 0;font-weight:600;'>Company:</td><td>{emp.company or 'N/A'}</td></tr>
                        <tr><td style='padding:4px 0;font-weight:600;'>Confirmation Date:</td><td>{today()}</td></tr>
                    </table>
                </div>
                <p style='font-size:14px;'>
                    We appreciate your dedication, contributions, and commitment to the organization and look forward to your continued growth and success with us.
                </p>
                <p style='margin-top:25px;font-size:13.5px;color:#4b5563;'>
                    Warm regards,<br>
                    <strong>Human Resources Team</strong><br>
                    {emp.company or 'Aionion Group'}
                </p>
            </div>
            <div style='background:#f8fafc;padding:12px 20px;font-size:12px;color:#64748b;border-top:1px solid #e2e8f0;text-align:center;'>
                This is an automated HR notification. CC: Human Resources Team & Reporting Manager.
            </div>
        </div>
        """

        if to_recipients:
            frappe.sendmail(
                recipients=to_recipients,
                cc=cc_list if cc_list else None,
                sender=get_hr_sender(),
                subject=confirm_subject,
                message=confirm_message
            )

        frappe.db.commit()

        frappe.respond_as_web_page(
            title="Confirmed",
            html=f"""
            <div style="text-align:center;padding:60px;font-family:Arial;">
                <h2 style="color:#28a745;">✅ Employee Confirmed Successfully</h2>
                <p><strong>{emp.employee_name}</strong> has been confirmed as a permanent employee.</p>
                <p>Official confirmation notice has been dispatched to employee with HR team and Manager in CC.</p>
            </div>
            """
        )

    elif action == "extend":
        current_end = getdate(emp.custom_probation_end_date)
        new_end = add_months(current_end, 2)
        emp.custom_probation_end_date = new_end
        emp.custom_probation_notified = 0
        emp.custom_probation_status = "Not Confirmed"
        emp.save(ignore_permissions=True)
        emp.add_comment("Info", decision_key)
        frappe.db.commit()

        # Recipient: TO Employee, CC: Only HR Manager
        to_recipients = [employee_email] if employee_email else cc_hr_list
        cc_list = [em for em in cc_hr_list if em not in to_recipients]

        formatted_end = new_end.strftime('%d-%m-%Y') if hasattr(new_end, 'strftime') else str(new_end)
        extend_subject = f"Probation Period Update - {emp.employee_name}"
        extend_message = f"""
        <div style='font-family:Arial,sans-serif;max-width:650px;margin:0 auto;border:1px solid #e5e7eb;border-radius:8px;overflow:hidden;'>
            <div style='background:linear-gradient(135deg, #d97706 0%, #b45309 100%);padding:25px;text-align:center;'>
                <h2 style='color:#ffffff;margin:0;font-size:22px;letter-spacing:0.5px;'>⏳ Probation Period Extension Notice</h2>
            </div>
            <div style='padding:30px;background:#ffffff;line-height:1.6;color:#374151;'>
                <p style='font-size:15px;'>Dear <strong>{emp.employee_name}</strong>,</p>
                <p style='font-size:14px;'>
                    This is to inform you that your probation period has been extended by <strong>2 months</strong> following your performance review.
                </p>
                <div style='background:#fffbeb;border-left:4px solid #f59e0b;padding:15px;margin:20px 0;border-radius:4px;'>
                    <table style='width:100%;font-size:13.5px;color:#1e293b;'>
                        <tr><td style='padding:4px 0;width:35%;font-weight:600;'>Employee ID:</td><td>{emp.name}</td></tr>
                        <tr><td style='padding:4px 0;font-weight:600;'>Designation:</td><td>{emp.designation or 'N/A'}</td></tr>
                        <tr><td style='padding:4px 0;font-weight:600;'>Department:</td><td>{emp.department or 'N/A'}</td></tr>
                        <tr><td style='padding:4px 0;font-weight:600;'>Company:</td><td>{emp.company or 'N/A'}</td></tr>
                        <tr><td style='padding:4px 0;font-weight:600;'>Revised End Date:</td><td><strong>{formatted_end}</strong></td></tr>
                    </table>
                </div>
                <p style='font-size:14px;'>
                    During this extended period, you will have additional opportunity to align with your role expectations in coordination with your Reporting Manager.
                </p>
                <p style='margin-top:25px;font-size:13.5px;color:#4b5563;'>
                    Warm regards,<br>
                    <strong>Human Resources Team</strong><br>
                    {emp.company or 'Aionion Group'}
                </p>
            </div>
            <div style='background:#f8fafc;padding:12px 20px;font-size:12px;color:#64748b;border-top:1px solid #e2e8f0;text-align:center;'>
                This is an automated HR notification. CC: Human Resources Team & Reporting Manager.
            </div>
        </div>
        """

        if to_recipients:
            frappe.sendmail(
                recipients=to_recipients,
                cc=cc_list if cc_list else None,
                sender=get_hr_sender(),
                subject=extend_subject,
                message=extend_message
            )

        frappe.db.commit()

        frappe.respond_as_web_page(
            title="Extended",
            html=f"""
            <div style="text-align:center;padding:60px;font-family:Arial;">
                <h2 style="color:#ffc107;">⏳ Probation Extended</h2>
                <p>Probation for <strong>{emp.employee_name}</strong> has been extended by 2 months.</p>
                <p>New end date: <strong>{formatted_end}</strong></p>
                <p>Official extension notice has been dispatched to employee with HR team and Manager in CC.</p>
            </div>
            """
        )


@frappe.whitelist()
def get_last_employee_id(company):
    user = frappe.session.user
    if user != "Administrator" and not (set(frappe.get_roles(user)) & {"HR Manager", "HR User", "System Manager"}):
        frappe.throw("Not permitted", frappe.PermissionError)
    import re
    from collections import defaultdict

    result = frappe.get_all(
        "Employee",
        filters={"company": company},
        fields=["name"]
    )
    if not result:
        return {"last_id": None, "next_id": None}

    # Group employees by their ID prefix (e.g. QSS, ACM)
    prefix_groups = defaultdict(list)
    for r in result:
        match = re.match(r'^([A-Za-z]+)(\d+)$', r.name)
        if match:
            prefix = match.group(1)
            number = int(match.group(2))
            pad_length = len(match.group(2))
            prefix_groups[prefix].append((number, pad_length, r.name))

    if not prefix_groups:
        return {"last_id": None, "next_id": None}

    # Pick the prefix with the MOST employees (the company's actual naming series)
    # rather than just whichever number happens to be numerically highest
    dominant_prefix = max(prefix_groups, key=lambda p: len(prefix_groups[p]))
    group = prefix_groups[dominant_prefix]

    # Within that correct prefix, find the highest number
    group.sort(key=lambda x: x[0], reverse=True)
    highest_number, pad_length, last_id = group[0]

    next_number = highest_number + 1
    next_id = dominant_prefix + str(next_number).zfill(pad_length)

    return {"last_id": last_id, "next_id": next_id}


@frappe.whitelist()
def get_employee_policies(employee):
    from hrms_custom.api.attendance_report import is_authorized_attendance_viewer
    if not is_authorized_attendance_viewer(employee):
        frappe.throw("Not permitted to view policies for this employee.", frappe.PermissionError)
    company = frappe.db.get_value("Employee", employee, "company")

    if not company:
        return []

    policy_names = frappe.get_all(
        "HR Policy Company",
        filters={"company": company},
        pluck="parent"
    )

    if not policy_names:
        return []

    return frappe.get_all(
        "HR Policy",
        filters={
            "name": ["in", policy_names],
            "is_active": 1
        },
        fields=["name", "policy_name", "policy_pdf"],
        order_by="policy_name asc"
    )

ONBOARDING_WEB_FORMS = {
    "Employee Registration Form": {"doctype": "Employee Registration Form", "route": "employee-registration-form", "desk_route": "employee-registration-form", "trackable": True, "print_format": "Employee Registration Form - Print"},
    "Employee Fraternization Policy": {"doctype": "Employee Fraternization Policy", "route": "employee-fraternization-policy", "desk_route": "employee-fraternization-policy", "trackable": True, "print_format": "Employee Fraternization Policy"},
    "Form 11": {"doctype": "Form 11", "route": "Form11", "desk_route": "form-11", "trackable": True, "print_format": "Form 11"},
    "Employee Agreement": {"doctype": "Employee Agreement", "route": "employee-agreement-form", "desk_route": "employee-agreement", "trackable": True, "print_format": "Employee Agreement - Print"},
    "ESI Enrollment": {"doctype": "ESI Enrollment", "route": "esi-enrollment", "desk_route": "esi-enrollment", "trackable": True, "print_format": "ESI EPF Enrollment - Form Print"},
}

def _build_tracked_links(employee, base_url):
    links_html = ""
    labels = []
    for label, cfg in ONBOARDING_WEB_FORMS.items():
        if cfg["trackable"] and employee:
            url = f"{base_url}/api/method/hrms_custom.api.open_onboarding_form?doctype={urllib.parse.quote(cfg['doctype'])}&route={cfg['route']}&employee={employee}"
        else:
            url = f"{base_url}/{cfg['route']}"
        links_html += (
            "<p style='margin:10px 0;'><a href='" + url + "' "
            "style='color:#1B4F8A;font-weight:bold;text-decoration:none;'>&#8594; "
            + label + "</a></p>"
        )
        labels.append(label)
    return links_html, labels


@frappe.whitelist()
def send_onboarding_forms_email(employee_onboarding):
    doc = frappe.get_doc("Employee Onboarding", employee_onboarding)

    applicant_email = None
    applicant_name = doc.employee_name or "Candidate"

    if doc.job_applicant:
        applicant_email = frappe.db.get_value("Job Applicant", doc.job_applicant, "email_id")
        fetched_name = frappe.db.get_value("Job Applicant", doc.job_applicant, "applicant_name")
        if fetched_name:
            applicant_name = fetched_name

    if not applicant_email and getattr(doc, "employee", None):
        applicant_email = frappe.db.get_value("Employee", doc.employee, "personal_email")

    if not applicant_email:
        frappe.throw("No applicant/employee email found to send the forms to.")

    # Get HR Manager emails for CC
    hr_manager_users = frappe.get_all(
        "Has Role",
        filters={"role": "HR Manager", "parenttype": "User"},
        fields=["parent"]
    )
    hr_manager_emails = []
    for u in hr_manager_users:
        email = frappe.db.get_value("User", u.parent, "email")
        if email:
            hr_manager_emails.append(email)

    base_url = get_url()
    employee = getattr(doc, "employee", None)

    links_html, _ = _build_tracked_links(employee, base_url)

    subject = "Action Required: Complete Your Onboarding Forms - " + (doc.get('company') or "")
    message = (
        "<div style='font-family:Arial,sans-serif;max-width:600px;margin:0 auto;'>"
        "<div style='background:#1B4F8A;padding:20px;text-align:center;'>"
        "<h2 style='color:white;margin:0;'>Onboarding Forms</h2>"
        "<p style='color:#cce0ff;margin:5px 0;'>" + (doc.get('company') or "") + "</p>"
        "</div>"
        "<div style='padding:30px;background:#f9f9f9;'>"
        "<p>Dear <b>" + applicant_name + "</b>,</p>"
        "<p>Welcome aboard! As part of your onboarding, please complete the "
        "following forms at your earliest convenience so we can proceed with "
        "your joining formalities:</p>"
        + links_html +
        "<p style='margin-top:20px;color:#555;'>Please complete all forms "
        "before your joining date. If you face any issues, contact HR.</p>"
        "<p>For any queries contact: "
        "<a href='mailto:hr@aionioncapital.com'>hr@aionioncapital.com</a></p>"
        "<p>Warm Regards,<br><b>HR Team</b><br>" + (doc.get("company") or "") + "</p>"
        "</div>"
        "<div style='background:#1B4F8A;padding:10px;text-align:center;'>"
        "<p style='color:#cce0ff;margin:0;font-size:12px;'>" + (doc.get('company') or "") + " HRMS</p>"
        "</div>"
        "</div>"
    )

    frappe.sendmail(
        recipients=[applicant_email],
        sender=get_hr_sender(),
        subject=subject,
        message=message,
        cc=hr_manager_emails,
        reference_doctype="Employee Onboarding",
        reference_name=doc.name,
    )

    frappe.db.set_value("Employee Onboarding", doc.name, "custom_forms_sent_on", now())
    frappe.db.commit()
    return {"success": True, "message": f"Onboarding forms sent to {applicant_email}"}



@frappe.whitelist()
def send_onboarding_forms_to_employee(dispatch_name):
    doc = frappe.get_doc("Onboarding Form Dispatch", dispatch_name)

    if doc.send_count >= 2:
        frappe.throw("This employee has already received the onboarding forms twice. Contact system admin to override.")

    if not doc.employee_email:
        frappe.throw("No email address set for this employee.")

    # Get HR Manager emails for CC
    hr_manager_users = frappe.get_all(
        "Has Role",
        filters={"role": "HR Manager", "parenttype": "User"},
        fields=["parent"]
    )
    hr_manager_emails = []
    for u in hr_manager_users:
        email = frappe.db.get_value("User", u.parent, "email")
        if email:
            hr_manager_emails.append(email)

    base_url = get_url()
    employee = doc.employee

    links_html, forms_sent = _build_tracked_links(employee, base_url)

    subject = "Action Required: Complete Your Onboarding Forms - " + (doc.get('company') or "")
    message = (
        "<div style='font-family:Arial,sans-serif;max-width:600px;margin:0 auto;'>"
        "<div style='background:#1B4F8A;padding:20px;text-align:center;'>"
        "<h2 style='color:white;margin:0;'>Onboarding Forms</h2>"
        "<p style='color:#cce0ff;margin:5px 0;'>" + (doc.get('company') or "") + "</p>"
        "</div>"
        "<div style='padding:30px;background:#f9f9f9;'>"
        "<p>Dear <b>" + (doc.employee_name or "Employee") + "</b>,</p>"
        "<p>Please complete the following onboarding forms at your earliest convenience:</p>"
        + links_html +
        "<p style='margin-top:20px;color:#555;'>If you face any issues, contact HR.</p>"
        "<p>Warm Regards,<br><b>HR Team</b><br>" + (doc.get("company") or "") + "</p>"
        "</div>"
        "<div style='background:#1B4F8A;padding:10px;text-align:center;'>"
        "<p style='color:#cce0ff;margin:0;font-size:12px;'>" + (doc.get('company') or "") + " HRMS</p>"
        "</div>"
        "</div>"
    )

    frappe.sendmail(
        recipients=[doc.employee_email],
        sender=get_hr_sender(),
        subject=subject,
        message=message,
        cc=hr_manager_emails,
        reference_doctype="Onboarding Form Dispatch",
        reference_name=doc.name,
    )

    doc.append("dispatch_log", {
        "sent_on": now(),
        "sent_by": frappe.session.user,
        "forms_included": ", ".join(forms_sent),
    })
    doc.send_count = (doc.send_count or 0) + 1
    doc.last_sent_on = now()
    doc.save()
    frappe.db.commit()
    return {"success": True, "message": f"Onboarding forms sent to {doc.employee_email}"}

@frappe.whitelist(allow_guest=True)
def open_onboarding_form(doctype, route, employee):
    if frappe.session.user == "Guest":
        current_url = frappe.request.url
        frappe.local.response["type"] = "redirect"
        frappe.local.response["location"] = f"/login?redirect-to={urllib.parse.quote(current_url)}"
        return

    tracker = frappe.db.get_value(
        "Form Fill Tracker",
        {"employee": employee, "form_doctype": doctype},
        ["name", "record_name", "fill_count"],
        as_dict=True
    )

    if tracker and tracker.fill_count >= 2:
        frappe.respond_as_web_page(
            title="Submission Limit Reached",
            html="""
            <div style="text-align:center;padding:60px;font-family:Arial;">
                <h2 style="color:#A32D2D;">Submission Limit Reached</h2>
                <p>You have already submitted this form the maximum number of times (2).</p>
                <p>If you need to make further changes, please contact HR directly.</p>
            </div>
            """
        )
        return

    desk_route = ONBOARDING_WEB_FORMS.get(doctype, {}).get("desk_route", route)

    if tracker and tracker.record_name and frappe.db.exists(doctype, tracker.record_name):
        frappe.local.response["type"] = "redirect"
        frappe.local.response["location"] = f"/app/{desk_route}/{tracker.record_name}"
    else:
        frappe.local.response["type"] = "redirect"
        frappe.local.response["location"] = f"/app/{desk_route}/new?employee={employee}"


@frappe.whitelist()
def get_form_fill_status(employee):
    """
    Generic status tracker used by BOTH Employee Onboarding and Onboarding Form Dispatch.
    A record existing (Draft OR Submitted) counts as 'Filled'.
    """
    if not employee:
        return {}
    from hrms_custom.api.attendance_report import is_authorized_attendance_viewer
    if not is_authorized_attendance_viewer(employee):
        frappe.throw("Not permitted to view onboarding status for this employee.", frappe.PermissionError)

    status = {}
    for label, cfg in ONBOARDING_WEB_FORMS.items():
        if not cfg["trackable"]:
            status[label] = {"status": "Not Tracked", "record_name": None, "docstatus": None}
            continue

        row = frappe.db.get_value(
            cfg["doctype"], {"employee": employee}, ["name", "docstatus"], as_dict=True
        )
        if row:
            docstatus_label = {0: "Draft", 1: "Submitted", 2: "Cancelled"}.get(row.docstatus, "Draft")
            status[label] = {
                "status": f"Filled ({docstatus_label})",
                "record_name": row.name,
                "docstatus": row.docstatus,
            }
        else:
            status[label] = {"status": "Not Filled", "record_name": None, "docstatus": None}

    return status


@frappe.whitelist()
def download_onboarding_documents(employee):
    """
    Downloads ONE merged PDF of every form the employee has actually filled
    (Draft or Submitted both count). Forms not filled are simply skipped and
    reported back in the 'pending' list — this never hard-fails.
    """
    if not employee:
        frappe.throw("Employee is required.")
    from hrms_custom.api.attendance_report import is_authorized_attendance_viewer
    if not is_authorized_attendance_viewer(employee):
        frappe.throw("Not permitted to download documents for this employee.", frappe.PermissionError)

    from pypdf import PdfWriter
    import io

    writer = PdfWriter()
    available = []
    pending = []

    for label, cfg in ONBOARDING_WEB_FORMS.items():
        if not cfg["trackable"]:
            continue
        row = frappe.db.get_value(cfg["doctype"], {"employee": employee}, "name")
        if row:
            try:
                pdf_bytes = frappe.get_print(cfg["doctype"], row, print_format=cfg.get("print_format"), as_pdf=True)
                writer.append(io.BytesIO(pdf_bytes))
                available.append(label)
            except Exception as e:
                frappe.log_error(str(e), f"Onboarding PDF merge error: {label}")
                pending.append(label)
        else:
            pending.append(label)

    if not available:
        frappe.respond_as_web_page(
            title="Nothing to Download",
            html="""
            <div style="text-align:center;padding:60px;font-family:Arial;">
                <h2 style="color:#A32D2D;">Nothing to Download Yet</h2>
                <p>This employee hasn't filled out any onboarding forms yet.</p>
                <p>Please complete at least one form before downloading.</p>
            </div>
            """
        )
        return

    output = io.BytesIO()
    writer.write(output)
    output.seek(0)

    frappe.local.response.filename = f"{employee}_onboarding_documents.pdf"
    frappe.local.response.filecontent = output.getvalue()
    frappe.local.response.type = "download"

    frappe.msgprint(
        f"Downloaded: {', '.join(available)}"
        + (f"<br>Still pending: {', '.join(pending)}" if pending else "")
    )


# ----------------------------------------------------------------------
# Employee PWA field visibility overrides
# ----------------------------------------------------------------------
# hrms.api.get_doctype_fields drives what the employee PWA renders for a
# doctype form. It filters by fieldtype only — it does not consult hidden
# or depends_on, so fields hidden on Desk still show up there. This
# override strips fields that must never reach the PWA, per doctype.

PWA_HIDDEN_FIELDS = {
    "Attendance Request": {
        "custom_request_type",
        "custom_permission_type",
        "half_day",
        "half_day_date",
        "shift",
        "custom_permission_from_time",
        "custom_permission_to_time",
        "custom_permission_hours",
        "include_holidays",
        "custom_employee_email",
        "custom_reporting_manager_email",
    },
    "Leave Application": {
        "follow_via_email",
    },
    "Compensatory Leave Request": {
        "leave_allocation",
        "amended_from",
    },
}

PWA_READ_ONLY_FIELDS = {
    "Leave Application": {
        "status",
        "leave_approver",
        "posting_date",
        "department",
    },
    "Attendance Request": {
        "department",
    },
    "Compensatory Leave Request": {
        "department",
    },
}


@frappe.whitelist()
def get_doctype_fields(doctype: str) -> list[dict]:
    from hrms.api import get_doctype_fields as hrms_get_doctype_fields

    fields = hrms_get_doctype_fields(doctype)
    hidden = PWA_HIDDEN_FIELDS.get(doctype)
    read_only = PWA_READ_ONLY_FIELDS.get(doctype, set())

    out = []
    for field in fields:
        fname = getattr(field, "fieldname", None) or (field.get("fieldname") if isinstance(field, dict) else None)
        if hidden and fname in hidden:
            continue

        f_dict = field.as_dict() if hasattr(field, "as_dict") else dict(field)
        if fname in read_only:
            f_dict["read_only"] = 1
        out.append(f_dict)

    if doctype == "Attendance Request":
        from hrms_custom.api.attendance import get_allocated_reasons
        allocated = get_allocated_reasons(as_dict=True)
        for field in out:
            if field.get("fieldname") in ("custom_from_time", "custom_to_time"):
                # FormField.vue has no native 'Time' widget; expose as 'Data' so PWA renders an <input>
                field["fieldtype"] = "Data"
            elif field.get("fieldname") == "reason":
                field["fieldtype"] = "Link"
                field["options"] = "Attendance Reason"
                if allocated:
                    field["documentList"] = allocated
                    field["linkFilters"] = {"name": ["in", [r["value"] for r in allocated]]}
                else:
                    field["documentList"] = []
                    field["read_only"] = 1
                    field["error_message"] = frappe._("No attendance reasons allocated to you — contact HR")

    return out

@frappe.whitelist()
def get_all_employees() -> list[dict]:
    """
    Returns scoped employee directory info for the PWA.
    HR / System Managers see all employees; non-HR users see only self,
    their direct/indirect reports_to downline, employees for whom they are
    leave_approver, and their own direct manager/leave_approver (without user_id).
    """
    user = frappe.session.user
    if not user or user == "Guest":
        frappe.throw("Authentication required", frappe.PermissionError)

    roles = set(frappe.get_roles(user))
    if user == "Administrator" or (roles & {"HR Manager", "HR User", "System Manager"}):
        return frappe.get_all(
            "Employee",
            fields=[
                "name",
                "employee_name",
                "designation",
                "department",
                "company",
                "reports_to",
                "user_id",
                "image",
                "status",
            ],
            limit=999999,
            order_by="employee_name asc",
        )

    from hrms_custom.hrms_custom.report.consolidated_attendance_sheet.consolidated_attendance_sheet import (
        _get_downward_chain,
    )

    allowed_names: set[str] = set()
    self_rows = frappe.get_all(
        "Employee",
        filters={"user_id": user, "status": "Active"},
        fields=["name", "reports_to", "leave_approver"],
        order_by="date_of_joining desc, creation desc",
        limit=1,
    )
    if self_rows:
        me = self_rows[0]
        allowed_names.add(me.name)
        allowed_names.update(_get_downward_chain(me.name))
        if me.reports_to:
            allowed_names.add(me.reports_to)
        if me.leave_approver:
            la_emp = frappe.db.get_value("Employee", {"user_id": me.leave_approver, "status": "Active"}, "name")
            if la_emp:
                allowed_names.add(la_emp)

    approvee_names = frappe.get_all("Employee", filters={"leave_approver": user}, pluck="name")
    allowed_names.update(approvee_names)

    if not allowed_names:
        return []

    rows = frappe.get_all(
        "Employee",
        filters={"name": ["in", list(allowed_names)]},
        fields=[
            "name",
            "employee_name",
            "designation",
            "department",
            "company",
            "reports_to",
            "image",
            "status",
        ],
        order_by="employee_name asc",
    )
    for r in rows:
        r["user_id"] = None
    return rows

