app_name = "hrms_custom"
app_title = "HRMS custom"
app_publisher = "ASHWIN"
app_description = "Customizations for HRMS"
app_email = "ashwinkumark59@gmail.com"
app_license = "mit"

app_include_js = [
    "/assets/hrms_custom/js/aionion_branding.js",
]

website_route_rules = [
    {"from_route": "/policies/<slug>", "to_route": "policies"},
]

doctype_list_js = {
    "Employee": "public/js/employee_list.js",
}

doctype_js = {
    "Employee": "public/js/employee.js",
    "Leave Application": "public/js/leave_application.js",
    "Attendance Request": "public/js/attendance_request.js",
    "Compensatory Leave Request": "public/js/compensatory_leave_request.js",
    "Appraisal Cycle": "public/js/appraisal_cycle.js",
    "Appraisal": "public/js/appraisal.js",
}

fixtures = [
    {
        "dt": "DocType",
        "filters": [["name", "=", "Offer Letter Print Settings"]],
    },
    {
        "dt": "DocType",
        "filters": [["name", "=", "Onboarding Task Contact"]],
    },
    "Onboarding Task Contact",
    {
        "dt": "Custom Field",
        "filters": [["module", "=", "HRMS custom"], ["dt", "!=", "HD Ticket"]],
    },
    {
        "dt": "Property Setter",
        "filters": [["module", "=", "HRMS custom"]],
    },
    {
        "dt": "Client Script",
        "filters": [["module", "=", "HRMS custom"]],
    },
    {
        "dt": "Server Script",
        "filters": [["module", "=", "HRMS custom"]],
    },
    {
        "dt": "Custom DocPerm",
        "filters": [["parent", "in", [
            "Attendance Request",
            "Shift Request",
            "Expense Claim",
            "Employee Advance",
            "Employee",
            "TA Reimbursement Claim",
            "Client Visit Proposal"
        ]]],
    },
    {
        "dt": "Workflow",
        "filters": [["name", "in", [
            "Attendance Request Approval",
            "TA Reimbursement Workflow",
            "Employee Onboarding Workflow",
            "Manpower Requisition Flow",
	    "Client Visit Proposal Approval"
        ]]],
    },
    {
        "dt": "Workflow State",
        "filters": [["name", "in", [
            "Draft",
            "Pending Approval",
            "Approved",
            "Rejected",
            "Pending RM Approval",
            "RM Rejected",
            "Pending Admin Verification",
            "Admin Rejected",
            "Pending Accounts Processing",
            "On Hold",
            "Processed",
            "Accounts Rejected",
            "Pending Manager Input",
            "Pending HR Review",
            "Onboarding In Progress",
            "Pending Hr Approval",
            "Pending Final Approval"
        ]]],
    },
    {
        "dt": "Workflow Action Master",
        "filters": [["name", "in", [
            "Submit for Approval",
            "Approve",
            "Reject",
            "Verify",
            "Process",
            "Hold",
            "Assign to Manager",
            "Submit Activities",
            "HR Approve & Start",
            "Submit for HR Approval",
            "HR Approve",
            "HR Reject",
            "Final Approve",
            "Final Reject"
        ]]],
    },
    {
        "dt": "Role",
        "filters": [["name", "in", [
            "TA Reporting Manager",
            "TA Admin Verifier",
            "TA Accounts Approver",
            "PMS Final Approver"
        ]]],
    },
    {
        "dt": "Attendance Reason Type",
        "filters": [["name", "in", [
            "Permission",
            "On Duty",
            "Missed Attendance",
            "Work From Home Allowance",
            "Week Off Credit"
        ]]],
    },
    {
        "dt": "Attendance Reason",
        "filters": [["is_active", "=", 1]],
    },
    {
        "dt": "Attendance Reason Allocation",
        "filters": [
            ["applies_to", "=", "Company"],
            ["company", "=", "AIONION CAPITAL (Demo)"],
            ["docstatus", "=", 1]
        ],
    },
    {
        "dt": "Employee Allowed Shift Location",
        "filters": [["enabled", "=", 1]],
    },
    {
        "dt": "Print Format",
        "filters": [["module", "=", "HRMS custom"]],
    },
    {
        "dt": "Report",
        "filters": [["module", "=", "HRMS custom"]],
    },
    {
        "dt": "Notification",
        "filters": [["name", "in", [
            "Joining Reminder 1 Day",
            "Joining Reminder 10 Days",
            "Joining Reminder 45 Days",
            "Notify Director After BH Approval",
            "TA Claim Submitted - Notify RM",
            "TA Claim RM Approved - Notify Admin",
            "TA Claim RM Rejected - Notify Employee",
            "TA Claim Admin Verified - Notify Accounts",
            "TA Claim Admin Rejected - Notify Employee",
            "TA Claim Processed - Notify Employee",
            "TA Claim On Hold - Notify Employee",
            "TA Claim Accounts Rejected - Notify Employee",
        ]]],
    },
    {
        "dt": "Web Form",
        "filters": [["name", "in", [
            "career-application",
            "job-application",
            "candidate-pre-offer-form",
            "employee-registration-form",
            "employee-fraternization-policy",
            "employee-agreement-form",
            "esi-enrollment",
            "employee-esi-pf"
        ]]],
    },
]

override_doctype_class = {
	"Job Applicant": "hrms_custom.overrides.job_applicant.CustomJobApplicant",
    "Employee Checkin": "hrms_custom.overrides.employee_checkin.MultiLocationEmployeeCheckin",
    "Attendance Request": "hrms_custom.overrides.attendance_request.CustomAttendanceRequest",
    "Employee Onboarding": "hrms_custom.overrides.employee_onboarding.CustomEmployeeOnboarding",
    "Shift Type": "hrms_custom.overrides.shift_type.CustomShiftType",
    "Leave Application": "hrms_custom.overrides.leave_application.CustomLeaveApplication",
    "Interview": "hrms_custom.overrides.interview.CustomInterview",
    "Compensatory Leave Request": "hrms_custom.overrides.compensatory_leave_request.CustomCompensatoryLeaveRequest",
    "Appraisal Cycle": "hrms_custom.overrides.appraisal_cycle.CustomAppraisalCycle",
    "Appraisal": "hrms_custom.overrides.appraisal.CustomAppraisal",
}

override_whitelisted_methods = {
    "erpnext.setup.doctype.employee.employee.deactivate_sales_person":
    "hrms_custom.overrides.employee.deactivate_sales_person",
    "hrms.api.get_doctype_fields":
    "hrms_custom.api.get_doctype_fields",
    "frappe.client.get_doc_permissions":
    "hrms_custom.api.get_doc_permissions",
    "frappe.model.workflow.get_transitions":
    "hrms_custom.api.get_transitions",
    "hrms.api.get_all_employees":
    "hrms_custom.api.employee.get_all_employees"
}

permission_query_conditions = {
    "Attendance Request": "hrms_custom.permissions.attendance_request.get_permission_query_conditions",
    "Employee": "hrms_custom.permissions.employee.get_permission_query_conditions",
    "TA Reimbursement Claim": "hrms_custom.permissions.ta_reimbursement_claim.get_permission_query_conditions",
    "Attendance": "hrms_custom.permissions.attendance.get_permission_query_conditions",
    "Employee Agreement": "hrms_custom.permissions.employee_agreement.get_permission_query_conditions",
    "Compensatory Leave Request": "hrms_custom.permissions.compensatory_leave_request.get_permission_query_conditions",
    "Appraisal": "hrms_custom.permissions.appraisal.get_permission_query_conditions",
    "PMS Goal Draft": "hrms_custom.permissions.pms_goal_draft.get_permission_query_conditions",
}

has_permission = {
    "TA Reimbursement Claim": "hrms_custom.permissions.ta_reimbursement_claim.has_permission",
    "Employee Agreement": "hrms_custom.permissions.employee_agreement.has_permission",
    "Compensatory Leave Request": "hrms_custom.permissions.compensatory_leave_request.has_permission",
    "Attendance": "hrms_custom.permissions.attendance.has_permission",
    "Attendance Request": "hrms_custom.permissions.attendance_request.has_permission",
    "Appraisal": "hrms_custom.permissions.appraisal.has_permission",
    "PMS Goal Draft": "hrms_custom.permissions.pms_goal_draft.has_permission",
}

scheduler_events = {
    "cron": {
        "30 3 * * *": [
            "hrms_custom.hrms_custom.utils.upcoming_holiday_notification.send_upcoming_holiday_notifications"
        ],
        "30 2 * * *": [
            "hrms_custom.hrms_custom.utils.missing_attendance_email.send_missing_attendance_emails_for_yesterday",
            "hrms_custom.employee_tree.repair_if_broken"
        ],
        "40 2 * * *": [
            "hrms_custom.hrms_custom.utils.grace_lop_email.send_grace_lop_emails_for_yesterday"
        ],
        "0 3 * * *": [
            "hrms_custom.hrms_custom.utils.lop_summary_email.send_lop_summary_emails"
        ]
    },
    "daily": [
        "hrms_custom.hrms_custom.utils.document_alerts.send_document_alerts",
        "hrms_custom.hrms_custom.utils.pms_notifications.send_pms_daily_reminders_and_results"
    ],
    "hourly": [
        "hrms_custom.tasks.auto_close_stale_checkins.execute",
        "hrms_custom.api.leegality.reconcile_pending_esigns"
    ],
    "hourly_long": [
        "hrms_custom.hrms_custom.utils.force_absent_missing_checkout.execute"
    ]
}

after_migrate = [
    "hrms_custom.hrms_custom.utils.fix_employee_permission.fix_employee_role_permission",
    "hrms_custom.utils.workspace_sidebar.sync_attendance_dashboard_and_sidebar"
]

# Patches frappe.desk.form.document_follow.follow_document (and frappe.model.document's
# bound reference to it) to accept non-str doc_name, e.g. for autoincrement-named
# doctypes such as PWA Notification. See hrms_custom/monkey_patches.py for the full
# explanation and the exact upstream condition under which this can be deleted.
before_request = ["hrms_custom.monkey_patches.apply"]
before_job = ["hrms_custom.monkey_patches.apply"]

doc_events = {
    "Employee": {
        "validate": "hrms_custom.hrms_custom.utils.probation_utils.validate_probation_status",
        "after_insert": "hrms_custom.hrms_custom.utils.user_permissions.create_user_permission_for_employee",
        "on_update": [
            "hrms_custom.hrms_custom.utils.user_permissions.create_user_permission_for_employee",
            "hrms_custom.employee_tree.log_if_tree_broken"
        ]
    },
    "Salary Slip": {
        "before_save": "hrms_custom.hrms_custom.utils.salary_slip_tracker.log_salary_component_changes"
    },
    "Attendance": {
        "validate": "hrms_custom.hrms_custom.utils.attendance_lock.check_attendance_lock",
        "on_submit": "hrms_custom.overrides.attendance_request.sync_approved_permission_to_attendance",
        "before_cancel": [
            "hrms_custom.hrms_custom.utils.attendance_lock.check_attendance_lock",
            "hrms_custom.overrides.compensatory_leave_request.check_approved_comp_off_before_attendance_cancel",
        ],
    },
    "Employee Checkin": {
        "after_insert": "hrms_custom.overrides.attendance_request.sync_permission_window_from_checkin",
    },
    "Leave Application": {
        "validate": "hrms_custom.hrms_custom.utils.attendance_lock.check_leave_application_lock",
        "before_submit": "hrms_custom.hrms_custom.utils.attendance_lock.check_leave_application_lock",
        "before_cancel": "hrms_custom.hrms_custom.utils.attendance_lock.check_leave_application_cancel_lock",
    },
    "Attendance Request": {
        "validate": "hrms_custom.hrms_custom.utils.attendance_lock.check_attendance_request_lock",
        "before_submit": "hrms_custom.hrms_custom.utils.attendance_lock.check_attendance_request_lock",
        "before_cancel": "hrms_custom.hrms_custom.utils.attendance_lock.check_attendance_request_cancel_lock",
    },
    "Compensatory Leave Request": {
        "validate": "hrms_custom.hrms_custom.utils.attendance_lock.check_compensatory_leave_request_lock",
        "before_submit": [
            "hrms_custom.overrides.compensatory_leave_request.validate_self_approval",
            "hrms_custom.hrms_custom.utils.attendance_lock.check_compensatory_leave_request_lock",
        ],
        "before_cancel": "hrms_custom.hrms_custom.utils.attendance_lock.check_compensatory_leave_request_cancel_lock",
    },
    "Employee Registration Form": {
        "on_update": "hrms_custom.hrms_custom.utils.form_fill_tracking.increment_fill_count"
    },
    "Employee Fraternization Policy": {
        "on_update": "hrms_custom.hrms_custom.utils.form_fill_tracking.increment_fill_count"
    },
    "Employee Agreement": {
        "on_update": "hrms_custom.hrms_custom.utils.form_fill_tracking.increment_fill_count"
    },
    "ESI Enrollment": {
        "on_update": "hrms_custom.hrms_custom.utils.form_fill_tracking.increment_fill_count"
    },
    "Form 11": {
        "on_update": "hrms_custom.hrms_custom.utils.form_fill_tracking.increment_fill_count"
    },
    "Interview": {
        "before_insert": "hrms_custom.api.interview.generate_token"
    }
}


extend_bootinfo = "hrms_custom.utils.workspace_sidebar.extend_bootinfo"
