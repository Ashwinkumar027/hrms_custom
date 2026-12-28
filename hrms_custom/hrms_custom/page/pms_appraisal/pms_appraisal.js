frappe.pages["pms-appraisal"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("PMS Appraisal"),
		single_column: true,
	});
	wrapper.pms_app = new PMSAppraisalPage(page);
};

frappe.pages["pms-appraisal"].on_page_show = function (wrapper) {
	if (wrapper.pms_app) {
		wrapper.pms_app.route();
	}
};

const PMS_PERSPECTIVES = ["Financial", "Customer", "Process", "Team and Growth"];
const PMS_STEPS = [
	{ key: "goals", num: 1, title: "Goals", stages: ["Goal Setting", "Goal Rejected"] },
	{ key: "approval", num: 2, title: "Approval", stages: ["Pending Goal Approval"] },
	{ key: "self", num: 3, title: "Self-Rating", stages: ["Self Rating"] },
	{ key: "rev1", num: 4, title: "Appraiser Review", stages: ["Pending Review 1"] },
	{ key: "rev2", num: 5, title: "Reviewer Review", stages: ["Pending Review 2"] },
	{ key: "cal", num: 6, title: "Calibration", stages: ["Final Calibration"] },
	{ key: "done", num: 7, title: "Results", stages: ["Completed"] },
];

function esc(val) {
	return frappe.utils.escape_html(val == null ? "" : String(val));
}

function stripHtml(val) {
	if (!val) return "";
	const div = document.createElement("div");
	div.innerHTML = String(val);
	return div.textContent || div.innerText || "";
}

function stageDisplayLabel(stage) {
	if (stage === "Pending Review 1") return __("Appraiser Review");
	if (stage === "Pending Review 2") return __("Reviewer Review");
	return __(stage || "Goal Setting");
}

function ratingOptions(selected) {
	return ["", "1", "2", "3", "4", "5"]
		.map((v) => `<option value="${v}" ${String(selected || "") === v ? "selected" : ""}>${v || "Select (1–5)"}</option>`)
		.join("");
}

class PMSAppraisalPage {
	constructor(page) {
		this.page = page;
		this.$root = $('<div class="pms-app"></div>').appendTo(page.main);
		this.data = null;
		this.inFlight = false;
		this.viewingStepKey = null;
		this.inboxData = null;
		this.inboxCycleFilter = "";
		this.inboxSearch = "";
	}

	getAppraisalParam() {
		const params = new URLSearchParams(window.location.search);
		return params.get("appraisal") || "";
	}

	setUrlParam(name) {
		const url = name
			? `${window.location.pathname}?appraisal=${encodeURIComponent(name)}`
			: window.location.pathname;
		window.history.replaceState({}, "", url);
	}

	route() {
		const apr = this.getAppraisalParam();
		if (apr) {
			this.loadAppraisal(apr);
		} else {
			this.loadInbox(this.inboxCycleFilter);
		}
	}

	showLoading(msg) {
		this.$root.html(`<div class="pms-card pms-empty">${esc(msg || __("Loading..."))}</div>`);
	}

	showError(msg, retryFn) {
		this.$root.html(`
			<div class="pms-card">
				<div class="pms-alert danger">${esc(msg)}</div>
				<button type="button" class="btn btn-default btn-sm pms-retry-btn">${__("Retry")}</button>
				<button type="button" class="btn btn-link btn-sm pms-back-btn">${__("Back to My PMS Tasks")}</button>
			</div>
		`);
		this.$root.find(".pms-retry-btn").on("click", () => retryFn && retryFn());
		this.$root.find(".pms-back-btn").on("click", () => {
			this.setUrlParam("");
			this.loadInbox(this.inboxCycleFilter);
		});
	}

	loadInbox(cycleFilter) {
		this.viewingStepKey = null;
		this.page.set_title(__("PMS Appraisal — My Tasks"));
		this.page.clear_primary_action();
		this.page.clear_inner_toolbar();
		this.showLoading(__("Loading your PMS tasks..."));

		frappe.call({
			method: "hrms_custom.hrms_custom.page.pms_appraisal.pms_appraisal.get_my_pms_tasks",
			args: cycleFilter ? { appraisal_cycle: cycleFilter } : {},
			callback: (r) => {
				if (r.exc || !r.message) {
					this.showError(__("Unable to load PMS tasks."), () => this.loadInbox(cycleFilter));
					return;
				}
				this.inboxData = r.message;
				this.inboxCycleFilter = r.message.selected_cycle || "";
				this.renderInbox(r.message);
			},
			error: () => this.showError(__("Unable to load PMS tasks. Please retry."), () => this.loadInbox(cycleFilter)),
		});
	}

	filterRowsBySearch(rows) {
		const q = (this.inboxSearch || "").trim().toLowerCase();
		if (!q) return rows || [];
		return (rows || []).filter(
			(r) =>
				(r.employee_name || "").toLowerCase().includes(q) ||
				(r.employee || "").toLowerCase().includes(q) ||
				(r.appraisal_cycle || "").toLowerCase().includes(q) ||
				(r.stage_label || r.stage || "").toLowerCase().includes(q)
		);
	}

	renderInboxBucket(title, rows, emptyText) {
		const filtered = this.filterRowsBySearch(rows);
		if (!filtered.length) {
			return `
				<div class="pms-card">
					<h4 style="margin:0 0 8px;color:#0f2942;font-weight:700;">${esc(title)} (0)</h4>
					<div class="pms-empty">${esc(emptyText)}</div>
				</div>
			`;
		}
		const body = filtered
			.map((row) => {
				const stageCls = row.stage === "Completed" ? "success" : row.is_expired ? "danger" : "muted";
				const actionBadge = row.needs_my_action ? ` <span class="pms-pill warn">${__("Action Needed")}</span>` : "";
				const scoreTxt = row.final_score != null ? `${row.final_score.toFixed(2)}${row.final_grade ? ` (${esc(row.final_grade)})` : ""}` : "-";
				const label = row.stage_label || stageDisplayLabel(row.stage);
				return `
					<tr>
						<td><b>${esc(row.employee_name)}</b><br><span class="text-muted">${esc(row.employee)}</span></td>
						<td>${esc(row.appraisal_cycle)}</td>
						<td><span class="pms-pill ${stageCls}">${esc(label)}</span>${actionBadge}</td>
						<td>${row.deadline ? esc(row.deadline) : "-"}</td>
						<td>${scoreTxt}</td>
						<td><button type="button" class="btn btn-primary btn-xs pms-open-apr" data-name="${esc(row.name)}">${__("Open")}</button></td>
					</tr>
				`;
			})
			.join("");
		return `
			<div class="pms-card">
				<h4 style="margin:0 0 10px;color:#0f2942;font-weight:700;">${esc(title)} (${filtered.length})</h4>
				<div style="overflow-x:auto;">
					<table class="pms-table">
						<thead>
							<tr>
								<th>${__("Employee")}</th>
								<th>${__("Cycle")}</th>
								<th>${__("Stage")}</th>
								<th>${__("Deadline")}</th>
								<th>${__("Final Score")}</th>
								<th>${__("Action")}</th>
							</tr>
						</thead>
						<tbody>${body}</tbody>
					</table>
				</div>
			</div>
		`;
	}

	renderInbox(res) {
		const cycles = res.cycles || [];
		const cycleOptions = [`<option value="">${__("All Cycles")}</option>`]
			.concat(
				cycles.map(
					(c) => `<option value="${esc(c)}" ${this.inboxCycleFilter === c ? "selected" : ""}>${esc(c)}</option>`
				)
			)
			.join("");

		const toolbar = `
			<div class="pms-inbox-toolbar">
				<div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;">
					<select class="pms-inbox-cycle">${cycleOptions}</select>
					<input type="search" class="pms-inbox-search" value="${esc(this.inboxSearch)}" placeholder="${__("Search employee, ID, or stage...")}">
				</div>
				<button type="button" class="btn btn-default btn-xs pms-inbox-refresh">${__("Refresh")}</button>
			</div>
		`;

		const buckets = [
			this.renderInboxBucket(__("Self Appraisal"), res.my_own || [], __("No self appraisals found.")),
			this.renderInboxBucket(__("Action Needed by Me"), res.action_needed || [], __("No pending team actions right now.")),
			this.renderInboxBucket(__("Team Appraisals"), res.team_appraisals || [], __("No team appraisals to display.")),
		];
		if (res.is_hr_admin) {
			buckets.push(
				this.renderInboxBucket(
					__("All Employee Appraisals (View-Only)"),
					res.all_appraisals || [],
					__("No other employee appraisals found.")
				)
			);
		}

		this.$root.html(toolbar + buckets.join(""));

		this.$root.off(".pms");
		this.$root.on("click.pms", ".pms-open-apr", (e) => {
			const name = $(e.currentTarget).data("name");
			this.setUrlParam(name);
			this.loadAppraisal(name);
		});
		this.$root.on("change.pms", ".pms-inbox-cycle", (e) => {
			const val = $(e.currentTarget).val();
			this.inboxCycleFilter = val || "";
			this.loadInbox(this.inboxCycleFilter);
		});
		this.$root.on("input.pms", ".pms-inbox-search", (e) => {
			this.inboxSearch = $(e.currentTarget).val() || "";
			const activeEl = this.$root.find(".pms-inbox-search");
			const caret = e.currentTarget.selectionStart;
			this.renderInbox(this.inboxData);
			const nextEl = this.$root.find(".pms-inbox-search");
			if (nextEl.length) {
				nextEl.focus();
				try {
					nextEl[0].setSelectionRange(caret, caret);
				} catch (_err) {
					// ignore
				}
			}
			void activeEl;
		});
		this.$root.on("click.pms", ".pms-inbox-refresh", () => {
			this.loadInbox(this.inboxCycleFilter);
		});
	}

	loadAppraisal(name) {
		this.viewingStepKey = null;
		this.page.set_title(__("PMS Appraisal: {0}", [name]));
		this.page.clear_primary_action();
		this.page.clear_inner_toolbar();
		this.showLoading(__("Loading Appraisal {0}...", [name]));

		frappe.call({
			method: "hrms_custom.hrms_custom.page.pms_appraisal.pms_appraisal.get_pms_screen_data",
			args: { appraisal_name: name },
			callback: (r) => {
				if (r.exc || !r.message) {
					this.showError(__("Unable to open Appraisal {0}.", [name]), () => this.loadAppraisal(name));
					return;
				}
				this.data = r.message;
				this.renderScreen();
			},
			error: () => this.showError(__("Permission denied or unable to load Appraisal {0}.", [name]), () => this.loadAppraisal(name)),
		});
	}

	stageIndex(stage) {
		return PMS_STEPS.findIndex((s) => s.stages.includes(stage));
	}

	renderHeaderAndStepper(d) {
		const st = d.state || {};
		const curIdx = this.stageIndex(d.custom_pms_stage);
		const isGoalRejected = d.custom_pms_stage === "Goal Rejected";
		const isRev1SentBack =
			d.custom_pms_stage === "Pending Review 1" && Boolean((d.custom_goal_rejection_reason || "").trim());
		const isCompleted = d.custom_pms_stage === "Completed";

		const stepper = PMS_STEPS.map((s, idx) => {
			let cls = "";
			let icon = String(s.num);
			let subText = "";
			const isStepCompleted = isCompleted || idx < curIdx;
			const isClickable = (isStepCompleted && idx !== curIdx) || (idx === curIdx && Boolean(this.viewingStepKey));

			if (isStepCompleted) {
				cls = "done";
				icon = "&#10003;";
			} else if (idx === curIdx) {
				if (isGoalRejected && s.key === "goals") {
					cls = "rejected";
					icon = "&#10005;";
					subText = `<div class="pms-step-sub">${__("Rejected — Fix & Resubmit")}</div>`;
				} else if (isRev1SentBack && s.key === "rev1") {
					cls = "rejected";
					icon = "&#10005;";
					subText = `<div class="pms-step-sub">${__("Sent Back — Revise")}</div>`;
				} else {
					cls = "active";
					icon = String(s.num);
				}
			}

			if (isClickable) {
				cls += " clickable";
			}
			if (this.viewingStepKey === s.key) {
				cls += " viewing";
			}

			const clickableAttrs = isClickable
				? `data-step-key="${esc(s.key)}" data-is-current="${idx === curIdx ? "1" : "0"}" role="button" tabindex="0"`
				: "";
			const titleTxt = isClickable
				? idx === curIdx
					? __("Return to current stage: {0}", [s.title])
					: __("View completed stage: {0} (Read-Only)", [s.title])
				: __("Stage {0}: {1}", [s.num, s.title]);

			return `
				<div class="pms-step ${cls}" ${clickableAttrs} title="${esc(titleTxt)}">
					<div class="pms-step-circle" aria-hidden="true">${icon}</div>
					<div class="pms-step-meta">
						<div class="pms-step-kicker">${__("Stage {0}", [s.num])}</div>
						<div class="pms-step-name">${esc(s.title)}</div>
						${subText}
					</div>
				</div>`;
		}).join("");

		const badges = [`<span class="pms-pill">${esc(stageDisplayLabel(d.custom_pms_stage))}</span>`];
		if (st.deadline) {
			badges.push(`<span class="pms-pill ${st.is_expired ? "danger" : "warn"}">${__("Deadline")}: ${esc(st.deadline)}</span>`);
		}
		if (st.is_hr_view_only) {
			badges.push(`<span class="pms-pill muted">${__("View-Only (HR Admin)")}</span>`);
		}

		const alerts = [];
		if (this.viewingStepKey) {
			const viewedStep = PMS_STEPS.find((s) => s.key === this.viewingStepKey);
			alerts.push(`
				<div class="pms-history-banner">
					<span><b>${__("Viewing completed stage")}:</b> ${esc(viewedStep ? viewedStep.title : this.viewingStepKey)} (${__("Read-Only")})</span>
					<button type="button" class="btn btn-primary btn-xs pms-btn-back-current">${__("Back to Current Stage")}</button>
				</div>
			`);
		}
		if (!this.viewingStepKey && st.is_expired && st.is_assigned_actor) {
			alerts.push(`<div class="pms-alert danger">${__("Submission deadline expired — this screen is read-only. Please contact HR Admin for an extension.")}</div>`);
		}
		if (!this.viewingStepKey && d.custom_goal_rejection_reason && ["Goal Rejected", "Pending Review 1"].includes(d.custom_pms_stage)) {
			alerts.push(`<div class="pms-alert warn"><b>${__("Remarks / Rejection Note")}:</b> ${esc(d.custom_goal_rejection_reason)}</div>`);
		}

		const showPdf = ["Final Calibration", "Completed"].includes(d.custom_pms_stage);

		return `
			<div class="pms-stepper-card"><div class="pms-stepper">${stepper}</div></div>
			<div class="pms-card">
				<div class="pms-header-top">
					<div>
						<h2 class="pms-title">${esc(d.employee_name)} (${esc(d.employee)})</h2>
						<div class="pms-subtitle">
							${esc(d.appraisal_cycle)} &nbsp;|&nbsp; ${esc(d.name)} &nbsp;|&nbsp; ${esc(d.start_date)} to ${esc(d.end_date)}
						</div>
					</div>
					<div class="pms-badges">
						${badges.join("")}
						<button type="button" class="btn btn-default btn-xs pms-btn-inbox">${__("My PMS Tasks")}</button>
						${st.is_hr_admin ? `<button type="button" class="btn btn-default btn-xs pms-btn-desk">${__("Open Desk Form (Extensions / Admin)")}</button>` : ""}
						${st.can_open_final_report ? `<button type="button" class="btn btn-default btn-xs pms-btn-report">${__("Final KRA Report")}</button>` : ""}
						${showPdf ? `<button type="button" class="btn btn-primary btn-xs pms-btn-pdf">${__("Download Appraisal PDF")}</button>` : ""}
					</div>
				</div>
				<div class="pms-meta-grid">
					<div><div class="pms-meta-label">${__("Company")}</div>${esc(d.company)}</div>
					<div><div class="pms-meta-label">${__("Appraiser")}</div>${esc(d.custom_first_reporting_display)}</div>
					<div><div class="pms-meta-label">${__("Reviewer")}</div>${esc(d.custom_second_reporting_display)}</div>
					<div><div class="pms-meta-label">${__("Leadership (Final Report Editor)")}</div>${esc(d.custom_leadership_approver_display)}</div>
				</div>
			</div>
			${alerts.join("")}
		`;
	}

	renderCompletedStageReadOnly(d, stepKey) {
		const total = flt((d.kpis || []).reduce((a, r) => a + flt(r.weightage), 0), 2);
		const renderPerspectiveTable = (columns, rowRenderer) =>
			PMS_PERSPECTIVES.map((p) => {
				const rows = (d.kpis || []).filter((r) => r.perspective === p);
				if (!rows.length) return "";
				return `
					<div class="pms-perspective-card">
						<div class="pms-perspective-header"><h3 class="pms-perspective-title">${esc(p)}</h3></div>
						<div style="padding:0 14px 10px;">
							<table class="pms-table">
								<thead><tr>${columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>
								<tbody>${rows.map(rowRenderer).join("")}</tbody>
							</table>
						</div>
					</div>`;
			}).join("");

		if (stepKey === "goals" || stepKey === "approval") {
			const statusBadge =
				stepKey === "approval"
					? `<span class="pms-pill success">${d.custom_goals_locked ? __("Goals Approved & Locked") : __("Submitted for Approval")}</span>`
					: `<span class="pms-pill muted">${__("Submitted Goals")}</span>`;
			return `
				<div class="pms-weight-bar">
					<div><b>${__("Total Goal Weightage")}:</b> <span style="color:#166534;font-weight:700;">${total}% / 100%</span></div>
					${statusBadge}
				</div>
				${renderPerspectiveTable(
					[__("KRA"), __("KPI"), __("Target"), __("Weightage")],
					(r) => `<tr><td><b>${esc(r.kra)}</b></td><td>${esc(r.kpi_description)}</td><td>${esc(r.target_kpi)}</td><td>${esc(r.weightage)}%</td></tr>`
				)}
			`;
		}

		if (stepKey === "self") {
			const empLr = (d.learning_requests || []).filter((l) => l.requested_by !== "1st Reporting Manager");
			return `
				<div class="pms-weight-bar">
					<div><b>${__("Employee Self KRA Score")}:</b> <b>${d.custom_employee_kra_score.toFixed(2)} / 5.00</b></div>
					<span class="pms-pill success">${__("Completed")}</span>
				</div>
				${renderPerspectiveTable(
					[__("KRA / KPI"), __("Wt%"), __("Actual"), __("Self Rating"), __("Justification")],
					(r) => `<tr><td><b>${esc(r.kra)}</b><br><span class="text-muted">${esc(r.kpi_description)}</span></td><td>${esc(r.weightage)}%</td><td>${r.actual_achievement != null ? esc(r.actual_achievement) : "-"}</td><td><b>${esc(r.self_rating || "-")}</b></td><td>${esc(r.employee_justification || "-")}</td></tr>`
				)}
				<div class="pms-card">
					<h3 class="pms-perspective-title" style="margin-bottom:6px;">${__("Additional Projects Taken Up")}</h3>
					<div class="pms-readonly-box">${esc(stripHtml(d.custom_additional_projects || "") || "-")}</div>
				</div>
				<div class="pms-card">
					<h3 class="pms-perspective-title" style="margin-bottom:6px;">${__("Employee Learning Requests")}</h3>
					${empLr.length ? empLr.map((l) => `<div class="pms-readonly-box" style="margin-bottom:6px;"><b>${esc(l.topic_or_course)}</b> (${esc(l.where_to_learn || "-")}) — ${esc(l.how_to_learn || "-")}</div>`).join("") : `<div class="pms-empty" style="padding:6px 0;">${__("None")}</div>`}
				</div>
			`;
		}

		if (stepKey === "rev1") {
			const mgrLr = (d.learning_requests || []).filter((l) => l.requested_by === "1st Reporting Manager");
			return `
				<div class="pms-weight-bar">
					<div><b>${__("Appraiser KRA Score")}:</b> <b>${d.custom_manager_kra_score.toFixed(2)} / 5.00</b></div>
					<span class="pms-pill success">${__("Completed")}</span>
				</div>
				${renderPerspectiveTable(
					[__("KRA / KPI"), __("Self"), __("Appraiser Rating"), __("Appraiser Remarks")],
					(r) => `<tr><td><b>${esc(r.kra)}</b><br><span class="text-muted">${esc(r.kpi_description)}</span></td><td>${esc(r.self_rating || "-")}</td><td><b>${esc(r.manager_rating || "-")}</b></td><td>${esc(r.manager_remarks || "-")}</td></tr>`
				)}
				<div class="pms-card">
					<h3 class="pms-perspective-title" style="margin-bottom:6px;">${__("Appraiser Recommended Courses")}</h3>
					${mgrLr.length ? mgrLr.map((l) => `<div class="pms-readonly-box" style="margin-bottom:6px;"><b>${esc(l.topic_or_course)}</b> (${esc(l.where_to_learn || "-")}) — ${esc(l.how_to_learn || "-")}</div>`).join("") : `<div class="pms-empty" style="padding:6px 0;">${__("None")}</div>`}
				</div>
				<div class="pms-card">
					<h3 class="pms-perspective-title" style="margin-bottom:6px;">${__("Promotion Recommendation (Appraiser)")}</h3>
					<div class="pms-readonly-box">
						<b>${__("Recommend for Promotion?")}:</b> ${esc(d.custom_ready_for_promotion || "-")}
						${d.custom_ready_for_promotion === "Yes" ? `<br><b>${__("Requested Role")}:</b> ${esc(d.custom_requested_promotion_role || "-")}<br><b>${__("Reasons")}:</b> ${esc(d.custom_promotion_reasons || "-")}` : ""}
					</div>
				</div>
			`;
		}

		if (stepKey === "rev2") {
			return `
				<div class="pms-weight-bar">
					<div><b>${__("Reviewer KRA Score")}:</b> <b>${d.custom_reviewer_kra_score.toFixed(2)} / 5.00</b></div>
					<span class="pms-pill success">${__("Completed")}</span>
				</div>
				${renderPerspectiveTable(
					[__("KRA / KPI"), __("Self"), __("Appraiser"), __("Gap"), __("Reviewer Rating"), __("Reviewer Remarks")],
					(r) => `<tr><td><b>${esc(r.kra)}</b><br><span class="text-muted">${esc(r.kpi_description)}</span></td><td>${esc(r.self_rating || "-")}</td><td>${esc(r.manager_rating || "-")}</td><td>${esc(r.rating_gap)}</td><td><b>${esc(r.reviewer_rating || "-")}</b></td><td>${esc(r.reviewer_remarks || "-")}</td></tr>`
				)}
				<div class="pms-card">
					<h3 class="pms-perspective-title" style="margin-bottom:6px;">${__("Promotion Approval (Reviewer)")}</h3>
					<div class="pms-readonly-box">
						<b>${__("Decision")}:</b> ${esc(d.custom_reviewer_promotion_approval || "-")}
						${d.custom_reviewer_promotion_remarks ? `<br><b>${__("Remarks")}:</b> ${esc(d.custom_reviewer_promotion_remarks)}` : ""}
					</div>
				</div>
			`;
		}

		return this.renderScreen78Summary(d, true);
	}

	renderScreen() {
		try {
			const d = this.data;
			const stage = d.custom_pms_stage;
			let body = "";

			if (this.viewingStepKey) {
				body = this.renderCompletedStageReadOnly(d, this.viewingStepKey);
			} else if (stage === "Goal Setting" || stage === "Goal Rejected") {
				body = this.renderScreen2Goals(d);
			} else if (stage === "Pending Goal Approval") {
				body = this.renderScreen3Approval(d);
			} else if (stage === "Self Rating") {
				body = this.renderScreen4SelfRating(d);
			} else if (stage === "Pending Review 1") {
				body = this.renderScreen5Review1(d);
			} else if (stage === "Pending Review 2") {
				body = this.renderScreen6Review2(d);
			} else {
				body = this.renderScreen78Summary(d, false);
			}

			this.$root.html(this.renderHeaderAndStepper(d) + body);
			this.$root.off(".pms");
			this.bindCommonButtons(d);
			if (!this.viewingStepKey) {
				this.bindStageEvents(d);
			}
		} catch (err) {
			this.showError(
				__("UI render error: {0}", [err && err.message ? err.message : String(err)]),
				() => this.loadAppraisal(this.data && this.data.name)
			);
		}
	}

	renderScreen2Goals(d) {
		const canEdit = Boolean(d.state.can_act);
		const total = flt(
			(d.kpis || []).reduce((acc, r) => acc + flt(r.weightage), 0),
			2
		);
		const barColor = total === 100 ? "#16a34a" : total > 100 ? "#dc2626" : "#d97706";

		const cards = PMS_PERSPECTIVES.map((p) => {
			const rows = (d.kpis || []).filter((r) => r.perspective === p);
			const rowsHtml = rows.length
				? rows
						.map(
							(r) => `
						<div class="pms-kpi-row" data-row-idx="${r._ui_idx || ""}" data-row-name="${esc(r.name || "")}" data-perspective="${esc(p)}">
							<div class="pms-field">
								<label>${__("KRA")}</label>
								<input type="text" class="pms-in-kra" value="${esc(r.kra)}" ${canEdit ? "" : "disabled"} placeholder="${__("Key Result Area")}">
							</div>
							<div class="pms-field">
								<label>${__("KPI")}</label>
								<input type="text" class="pms-in-kpi" value="${esc(r.kpi_description)}" ${canEdit ? "" : "disabled"} placeholder="${__("Measurable KPI")}">
							</div>
							<div class="pms-field">
								<label>${__("Target KPI")}</label>
								<input type="number" step="any" min="0" class="pms-in-target" value="${r.target_kpi === "" || r.target_kpi == null ? "" : esc(r.target_kpi)}" ${canEdit ? "" : "disabled"}>
							</div>
							<div class="pms-field">
								<label>${__("Weightage (%)")}</label>
								<input type="number" step="any" min="0" max="100" class="pms-in-weight" value="${r.weightage === "" || r.weightage == null ? "" : esc(r.weightage)}" ${canEdit ? "" : "disabled"}>
							</div>
							<div>
								${canEdit ? `<button type="button" class="btn btn-default btn-sm pms-del-kpi" title="${__("Remove KPI")}">&times;</button>` : ""}
							</div>
						</div>`
						)
						.join("")
				: `<div class="pms-empty" style="padding:10px 0;">${__("No KPIs added under {0} (optional).", [p])}</div>`;

			return `
				<div class="pms-perspective-card">
					<div class="pms-perspective-header">
						<h3 class="pms-perspective-title">${esc(p)}</h3>
						${canEdit ? `<button type="button" class="btn btn-default btn-xs pms-add-kpi" data-perspective="${esc(p)}">+ ${__("Add KPI")}</button>` : ""}
					</div>
					<div class="pms-kpi-list">${rowsHtml}</div>
				</div>
			`;
		}).join("");

		return `
			<div class="pms-weight-bar">
				<div><b>${__("Overall Weightage")}:</b> <span class="pms-total-wt" style="color:${barColor};font-weight:700;">${total}% / 100%</span></div>
				<div class="pms-progress-track"><div class="pms-progress-fill" style="width:${Math.min(100, Math.max(0, total))}%;background:${barColor};"></div></div>
			</div>
			${cards}
			${
				canEdit
					? `<div class="pms-actions-bar">
							<span class="text-muted" style="font-size:12.5px;">${__("Add KPIs across any perspectives. Total weightage must equal exactly 100% before submitting.")}</span>
							<div style="display:flex;gap:8px;">
								<button type="button" class="btn btn-default pms-btn-save">${__("Save Draft")}</button>
								<button type="button" class="btn btn-primary pms-btn-submit-goals">${__("Submit Goals for Approval")}</button>
							</div>
						</div>`
					: ""
			}
		`;
	}

	renderScreen3Approval(d) {
		const canAct = Boolean(d.state.can_act);
		const total = flt((d.kpis || []).reduce((a, r) => a + flt(r.weightage), 0), 2);
		const cards = PMS_PERSPECTIVES.map((p) => {
			const rows = (d.kpis || []).filter((r) => r.perspective === p);
			if (!rows.length) return "";
			const trs = rows
				.map(
					(r) => `
					<tr>
						<td><b>${esc(r.kra)}</b></td>
						<td>${esc(r.kpi_description)}</td>
						<td style="text-align:right;">${esc(r.target_kpi)}</td>
						<td style="text-align:right;">${esc(r.weightage)}%</td>
					</tr>`
				)
				.join("");
			return `
				<div class="pms-perspective-card">
					<div class="pms-perspective-header"><h3 class="pms-perspective-title">${esc(p)}</h3></div>
					<div style="padding:0 14px 10px;">
						<table class="pms-table">
							<thead><tr><th>${__("KRA")}</th><th>${__("KPI")}</th><th style="text-align:right;">${__("Target")}</th><th style="text-align:right;">${__("Weightage")}</th></tr></thead>
							<tbody>${trs}</tbody>
						</table>
					</div>
				</div>`;
		}).join("");

		return `
			<div class="pms-weight-bar"><div><b>${__("Total Goal Weightage")}:</b> <span style="color:#166534;font-weight:700;">${total}% / 100%</span></div></div>
			${cards}
			${
				canAct
					? `<div class="pms-actions-bar">
							<span class="text-muted">${__("Approving permanently locks KPI targets & weightages and opens Self-Rating for the employee.")}</span>
							<div style="display:flex;gap:8px;">
								<button type="button" class="btn btn-danger pms-btn-reject">${__("Reject Goals")}</button>
								<button type="button" class="btn btn-primary pms-btn-approve">${__("Approve Goals")}</button>
							</div>
						</div>`
					: ""
			}
		`;
	}

	renderScreen4SelfRating(d) {
		const canEdit = Boolean(d.state.can_act);
		const cards = PMS_PERSPECTIVES.map((p) => {
			const rows = (d.kpis || []).filter((r) => r.perspective === p);
			if (!rows.length) return "";
			const body = rows
				.map(
					(r) => `
					<div class="pms-kpi-card" data-row-name="${esc(r.name)}">
						<div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:8px;">
							<div><b>${esc(r.kra)}</b> &mdash; ${esc(r.kpi_description)}</div>
							<div><span class="pms-pill muted">${__("Target")}: ${esc(r.target_kpi)}</span> <span class="pms-pill muted">${__("Weight")}: ${esc(r.weightage)}%</span></div>
						</div>
						<div class="pms-cols-3">
							<div class="pms-field">
								<label>${__("Actual Achievement (Optional)")}</label>
								<input type="number" step="any" min="0" class="pms-in-actual" value="${r.actual_achievement != null ? esc(r.actual_achievement) : ""}" ${canEdit ? "" : "disabled"} placeholder="${__("Optional")}">
							</div>
							<div class="pms-field">
								<label>${__("Self Rating (1–5)")} *</label>
								<select class="pms-in-self-rating" ${canEdit ? "" : "disabled"}>${ratingOptions(r.self_rating)}</select>
							</div>
							<div class="pms-field">
								<label>${__("Explanation & Justification")} *</label>
								<textarea class="pms-in-justification" ${canEdit ? "" : "disabled"} placeholder="${__("Explain your achievement and rating")}">${esc(r.employee_justification)}</textarea>
							</div>
						</div>
					</div>`
				)
				.join("");
			return `<div class="pms-perspective-card"><div class="pms-perspective-header"><h3 class="pms-perspective-title">${esc(p)}</h3></div><div class="pms-kpi-list">${body}</div></div>`;
		}).join("");

		const lrRows = (d.learning_requests || [])
			.map(
				(lr) => `
				<div class="pms-kpi-row pms-lr-row" style="grid-template-columns:1.2fr 1fr 1.4fr 36px;">
					<div class="pms-field"><label>${__("What to Learn / Course")}</label><input type="text" class="pms-lr-topic" value="${esc(lr.topic_or_course)}" ${canEdit ? "" : "disabled"}></div>
					<div class="pms-field"><label>${__("Where (Platform / LMS)")}</label><input type="text" class="pms-lr-where" value="${esc(lr.where_to_learn)}" ${canEdit ? "" : "disabled"}></div>
					<div class="pms-field"><label>${__("How / Course Details")}</label><input type="text" class="pms-lr-how" value="${esc(lr.how_to_learn)}" ${canEdit ? "" : "disabled"}></div>
					<div>${canEdit ? `<button type="button" class="btn btn-default btn-sm pms-del-lr">&times;</button>` : ""}</div>
				</div>`
			)
			.join("");

		return `
			${cards}
			<div class="pms-card">
				<div class="pms-field">
					<label>${__("Additional Projects Taken Up")}</label>
					<textarea class="pms-in-add-projects" ${canEdit ? "" : "disabled"}>${esc(stripHtml(d.custom_additional_projects || ""))}</textarea>
				</div>
			</div>
			<div class="pms-card">
				<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
					<h3 class="pms-perspective-title">${__("Learning & Course Recommendations")}</h3>
					${canEdit ? `<button type="button" class="btn btn-default btn-xs pms-add-lr">+ ${__("Add Learning Row")}</button>` : ""}
				</div>
				<div class="pms-lr-list">${lrRows || `<div class="pms-empty" style="padding:8px 0;">${__("No learning requests added yet.")}</div>`}</div>
			</div>
			${
				canEdit
					? `<div class="pms-actions-bar">
							<span class="text-muted">${__("Every KPI requires a 1–5 Self Rating and an Explanation & Justification. Actual Achievement is optional.")}</span>
							<div style="display:flex;gap:8px;">
								<button type="button" class="btn btn-default pms-btn-save">${__("Save Draft")}</button>
								<button type="button" class="btn btn-primary pms-btn-submit-self">${__("Submit Self-Rating")}</button>
							</div>
						</div>`
					: ""
			}
		`;
	}

	renderScreen5Review1(d) {
		const canEdit = Boolean(d.state.can_act);
		const cards = PMS_PERSPECTIVES.map((p) => {
			const rows = (d.kpis || []).filter((r) => r.perspective === p);
			if (!rows.length) return "";
			const body = rows
				.map(
					(r) => `
					<div class="pms-kpi-card" data-row-name="${esc(r.name)}">
						<div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;">
							<div><b>${esc(r.kra)}</b> &mdash; ${esc(r.kpi_description)}</div>
							<div><span class="pms-pill muted">${__("Target")}: ${esc(r.target_kpi)}</span> <span class="pms-pill muted">${__("Wt")}: ${esc(r.weightage)}%</span></div>
						</div>
						<div class="pms-cols-2">
							<div class="pms-readonly-box">
								<b>${__("Employee Self-Rating")}: ${esc(r.self_rating || "-")}</b> &nbsp;|&nbsp; ${__("Actual")}: ${r.actual_achievement != null ? esc(r.actual_achievement) : "-"}
								<div style="margin-top:4px;color:#475569;">${esc(r.employee_justification || "-")}</div>
							</div>
							<div class="pms-cols-2" style="margin-top:0;">
								<div class="pms-field">
									<label>${__("Appraiser Rating (1–5)")} *</label>
									<select class="pms-in-mgr-rating" ${canEdit ? "" : "disabled"}>${ratingOptions(r.manager_rating)}</select>
								</div>
								<div class="pms-field">
									<label>${__("Appraiser Remarks")} *</label>
									<textarea class="pms-in-mgr-remarks" required placeholder="${__("Mandatory remarks for this rating")}" ${canEdit ? "" : "disabled"}>${esc(r.manager_remarks)}</textarea>
								</div>
							</div>
						</div>
					</div>`
				)
				.join("");
			return `<div class="pms-perspective-card"><div class="pms-perspective-header"><h3 class="pms-perspective-title">${esc(p)}</h3></div><div class="pms-kpi-list">${body}</div></div>`;
		}).join("");

		const empLr = (d.learning_requests || []).filter((l) => l.requested_by !== "1st Reporting Manager");
		const mgrLr = (d.learning_requests || []).filter((l) => l.requested_by === "1st Reporting Manager");
		const promoIsYes = d.custom_ready_for_promotion === "Yes";
		const desigDatalist = (d.designations || [])
			.map((ds) => `<option value="${esc(ds)}"></option>`)
			.join("");

		return `
			${cards}
			<div class="pms-card">
				<h3 class="pms-perspective-title" style="margin-bottom:8px;">${__("Employee Learning Requests (Read-Only)")}</h3>
				${empLr.length ? empLr.map((l) => `<div class="pms-readonly-box" style="margin-bottom:6px;"><b>${esc(l.topic_or_course)}</b> (${esc(l.where_to_learn || "-")}) — ${esc(l.how_to_learn || "-")}</div>`).join("") : `<div class="pms-empty" style="padding:6px 0;">${__("None")}</div>`}
				<div style="display:flex;justify-content:space-between;align-items:center;margin:12px 0 8px;">
					<h3 class="pms-perspective-title">${__("Appraiser Recommended Courses")}</h3>
					${canEdit ? `<button type="button" class="btn btn-default btn-xs pms-add-lr" data-owner="1st Reporting Manager">+ ${__("Recommend Course")}</button>` : ""}
				</div>
				<div class="pms-lr-list">
					${mgrLr
						.map(
							(lr) => `
						<div class="pms-kpi-row pms-lr-row" data-owner="1st Reporting Manager" style="grid-template-columns:1.2fr 1fr 1.4fr 36px;">
							<div class="pms-field"><label>${__("Course")}</label><input type="text" class="pms-lr-topic" value="${esc(lr.topic_or_course)}" ${canEdit ? "" : "disabled"}></div>
							<div class="pms-field"><label>${__("Platform")}</label><input type="text" class="pms-lr-where" value="${esc(lr.where_to_learn)}" ${canEdit ? "" : "disabled"}></div>
							<div class="pms-field"><label>${__("Details")}</label><input type="text" class="pms-lr-how" value="${esc(lr.how_to_learn)}" ${canEdit ? "" : "disabled"}></div>
							<div>${canEdit ? `<button type="button" class="btn btn-default btn-sm pms-del-lr">&times;</button>` : ""}</div>
						</div>`
						)
						.join("")}
				</div>
			</div>
			<div class="pms-card">
				<h3 class="pms-perspective-title" style="margin-bottom:10px;">${__("Promotion Recommendation (Appraiser)")}</h3>
				<div class="pms-cols-2">
					<div class="pms-field">
						<label>${__("Recommend for Promotion?")} *</label>
						<select class="pms-in-promo" ${canEdit ? "" : "disabled"}>
							<option value="" ${!d.custom_ready_for_promotion ? "selected" : ""}>${__("Select")}</option>
							<option value="Yes" ${promoIsYes ? "selected" : ""}>${__("Yes")}</option>
							<option value="No" ${d.custom_ready_for_promotion === "No" ? "selected" : ""}>${__("No")}</option>
						</select>
					</div>
					<div class="pms-field pms-promo-req-wrap" style="${promoIsYes ? "" : "opacity:0.6;"}">
						<label>${__("Requested Promotion Role")} <span class="pms-promo-star" style="${promoIsYes ? "" : "display:none;"}">*</span></label>
						<input type="search" class="pms-in-promo-role" list="pms-designation-list" value="${esc(d.custom_requested_promotion_role || "")}" placeholder="${__("Search designation...")}" ${canEdit && promoIsYes ? "" : "disabled"} autocomplete="off">
						<datalist id="pms-designation-list">${desigDatalist}</datalist>
					</div>
					<div class="pms-field pms-promo-req-wrap" style="${promoIsYes ? "" : "opacity:0.6;"}">
						<label>${__("Promotion Reasons")} <span class="pms-promo-star" style="${promoIsYes ? "" : "display:none;"}">*</span></label>
						<textarea class="pms-in-promo-reasons" placeholder="${__("Required when recommending promotion")}" ${canEdit && promoIsYes ? "" : "disabled"}>${esc(d.custom_promotion_reasons)}</textarea>
					</div>
					<div class="pms-field">
						<label>${__("What the Employee Should Learn")}</label>
						<textarea class="pms-in-promo-plan" ${canEdit ? "" : "disabled"}>${esc(d.custom_promotion_learning_plan)}</textarea>
					</div>
				</div>
			</div>
			${
				canEdit
					? `<div class="pms-actions-bar">
							<span class="text-muted">${d.custom_second_reporting ? __("Submitting routes this appraisal to Reviewer.") : __("No Reviewer assigned — your rating will become the Final Rating.")}</span>
							<div style="display:flex;gap:8px;">
								<button type="button" class="btn btn-default pms-btn-save">${__("Save Draft")}</button>
								<button type="button" class="btn btn-primary pms-btn-submit-rev1">${__("Submit Appraiser Review")}</button>
							</div>
						</div>`
					: ""
			}
		`;
	}

	renderScreen6Review2(d) {
		const canEdit = Boolean(d.state.can_act);
		const cards = PMS_PERSPECTIVES.map((p) => {
			const rows = (d.kpis || []).filter((r) => r.perspective === p);
			if (!rows.length) return "";
			const body = rows
				.map(
					(r) => `
					<div class="pms-kpi-card" data-row-name="${esc(r.name)}">
						<div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;">
							<div><b>${esc(r.kra)}</b> &mdash; ${esc(r.kpi_description)}</div>
							<div><span class="pms-pill muted">${__("Wt")}: ${esc(r.weightage)}%</span> <span class="pms-pill ${flt(r.rating_gap) !== 0 ? "warn" : "muted"}">${__("Gap (Appraiser - Self)")}: ${esc(r.rating_gap)}</span></div>
						</div>
						<div class="pms-cols-3">
							<div class="pms-readonly-box"><b>${__("Self")}: ${esc(r.self_rating || "-")}</b><br>${esc(r.employee_justification || "-")}</div>
							<div class="pms-readonly-box"><b>${__("Appraiser")}: ${esc(r.manager_rating || "-")}</b><br>${esc(r.manager_remarks || "-")}</div>
							<div>
								<div class="pms-field"><label>${__("Reviewer Rating (1–5)")} *</label><select class="pms-in-rev-rating" ${canEdit ? "" : "disabled"}>${ratingOptions(r.reviewer_rating)}</select></div>
								<div class="pms-field" style="margin-top:6px;"><label>${__("Reviewer Remarks")} *</label><textarea class="pms-in-rev-remarks" required placeholder="${__("Mandatory remarks for this rating")}" ${canEdit ? "" : "disabled"}>${esc(r.reviewer_remarks)}</textarea></div>
							</div>
						</div>
					</div>`
				)
				.join("");
			return `<div class="pms-perspective-card"><div class="pms-perspective-header"><h3 class="pms-perspective-title">${esc(p)}</h3></div><div class="pms-kpi-list">${body}</div></div>`;
		}).join("");

		const promoBlock =
			d.custom_ready_for_promotion === "Yes"
				? `
					<div class="pms-card">
						<h3 class="pms-perspective-title" style="margin-bottom:8px;">${__("Promotion Approval (Reviewer)")}</h3>
						<div class="pms-readonly-box" style="margin-bottom:10px;">
							<b>${__("Requested Role")}:</b> ${esc(d.custom_requested_promotion_role || "-")} &nbsp;|&nbsp;
							<b>${__("Reasons")}:</b> ${esc(d.custom_promotion_reasons || "-")}
						</div>
						<div class="pms-cols-2">
							<div class="pms-field">
								<label>${__("Promotion Approval")} *</label>
								<select class="pms-in-rev-promo-approval" ${canEdit ? "" : "disabled"}>
									<option value="" ${!d.custom_reviewer_promotion_approval ? "selected" : ""}>${__("Select")}</option>
									<option value="Approved" ${d.custom_reviewer_promotion_approval === "Approved" ? "selected" : ""}>${__("Approved")}</option>
									<option value="Rejected" ${d.custom_reviewer_promotion_approval === "Rejected" ? "selected" : ""}>${__("Rejected")}</option>
								</select>
							</div>
							<div class="pms-field">
								<label>${__("Reviewer Promotion Remarks")}</label>
								<textarea class="pms-in-rev-promo-remarks" ${canEdit ? "" : "disabled"}>${esc(d.custom_reviewer_promotion_remarks)}</textarea>
							</div>
						</div>
					</div>`
				: `<div class="pms-card"><div class="pms-readonly-box"><b>${__("Recommend for Promotion?")}</b> ${esc(d.custom_ready_for_promotion || "No")}</div></div>`;

		return `
			${cards}
			${promoBlock}
			${
				canEdit
					? `<div class="pms-actions-bar">
							<button type="button" class="btn btn-danger pms-btn-sendback">${__("Send Back to Appraiser")}</button>
							<div style="display:flex;gap:8px;">
								<button type="button" class="btn btn-default pms-btn-save">${__("Save Draft")}</button>
								<button type="button" class="btn btn-primary pms-btn-submit-rev2">${__("Submit Reviewer Review (Finalize)")}</button>
							</div>
						</div>`
					: ""
			}
		`;
	}

	renderScreen78Summary(d, forceReadOnly) {
		const calBanner = d.custom_final_edited_by
			? `<div class="pms-alert warn"><b>${__("Leadership Calibration Applied")}:</b> ${__("Edited by")} <b>${esc(d.custom_final_edited_by)}</b><br><b>${__("Remark")}:</b> ${esc(d.custom_final_edit_remark || "-")}</div>`
			: "";
		const canCalibrate = !forceReadOnly && Boolean(d.state && d.state.can_calibrate);
		const sourceLabel = d.custom_second_reporting
			? __("Auto-fetched from Reviewer rating.")
			: __("Auto-fetched from Appraiser rating (no Reviewer assigned).");
		const calibrateCard = canCalibrate
			? `<div class="pms-card">
					<h3 class="pms-perspective-title" style="margin-bottom:4px;">${__("Final Rating Calibration (Leadership)")}</h3>
					<div class="text-muted" style="font-size:12px;margin-bottom:12px;">${esc(sourceLabel)} ${__("Adjust the overall Final KRA Score (0.00–5.00) with a mandatory remark.")}</div>
					<div class="pms-cols-2" style="align-items:start;">
						<div class="pms-field">
							<label>${__("Final KRA Score (0.00 – 5.00)")} *</label>
							<input type="number" step="0.01" min="0" max="5" class="pms-in-final-score" value="${esc(d.custom_final_kra_score.toFixed(2))}">
						</div>
						<div class="pms-field">
							<label>${__("Calibration Remark")} *</label>
							<textarea class="pms-in-final-remark" required placeholder="${__("Mandatory reason for final rating confirmation/change")}">${esc(d.custom_final_edit_remark || "")}</textarea>
						</div>
					</div>
					<div style="margin-top:12px;display:flex;justify-content:flex-end;">
						<button type="button" class="btn btn-primary pms-btn-save-calibration">${__("Save Final Rating")}</button>
					</div>
				</div>`
			: "";
		const rows = (d.kpis || [])
			.map(
				(r) => `
				<tr>
					<td>${esc(r.perspective)}</td>
					<td><b>${esc(r.kra)}</b><br><span class="text-muted">${esc(r.kpi_description)}</span></td>
					<td>${esc(r.target_kpi)}</td>
					<td>${esc(r.weightage)}%</td>
					<td><b>${esc(r.self_rating || "-")}</b><br><span class="text-muted">${esc(r.employee_justification)}</span></td>
					<td><b>${esc(r.manager_rating || "-")}</b><br><span class="text-muted">${esc(r.manager_remarks)}</span></td>
					<td><b>${esc(r.reviewer_rating || "-")}</b><br><span class="text-muted">${esc(r.reviewer_remarks)}</span></td>
				</tr>`
			)
			.join("");

		return `
			<div class="pms-score-grid">
				<div class="pms-score-tile"><div class="pms-meta-label">${__("Employee Self")}</div><div class="pms-score-val">${d.custom_employee_kra_score.toFixed(2)}</div></div>
				<div class="pms-score-tile"><div class="pms-meta-label">${__("Appraiser")}</div><div class="pms-score-val">${d.custom_manager_kra_score.toFixed(2)}</div></div>
				<div class="pms-score-tile"><div class="pms-meta-label">${__("Reviewer")}</div><div class="pms-score-val">${d.custom_reviewer_kra_score.toFixed(2)}</div></div>
				<div class="pms-score-tile final"><div class="pms-meta-label">${__("Final KRA Score")}</div><div class="pms-score-val">${d.custom_final_kra_score.toFixed(2)}</div></div>
				<div class="pms-score-tile final"><div class="pms-meta-label">${__("Final Grade")}</div><div class="pms-score-val">${esc(d.custom_final_grade || "-")}</div></div>
			</div>
			${calBanner}
			${calibrateCard}
			<div class="pms-card" style="overflow-x:auto;">
				<h3 class="pms-perspective-title" style="margin-bottom:10px;">${__("KRA & KPI Summary")}</h3>
				<table class="pms-table">
					<thead><tr><th>${__("Perspective")}</th><th>${__("KRA / KPI")}</th><th>${__("Target")}</th><th>${__("Wt%")}</th><th>${__("Self")}</th><th>${__("Appraiser")}</th><th>${__("Reviewer")}</th></tr></thead>
					<tbody>${rows}</tbody>
				</table>
			</div>
		`;
	}

	collectPayload(d) {
		const stage = d.custom_pms_stage;
		if (stage === "Goal Setting" || stage === "Goal Rejected") {
			const kpis = [];
			this.$root.find(".pms-kpi-row").each((_, el) => {
				const $el = $(el);
				const rawTarget = $el.find(".pms-in-target").val();
				const rawWeight = $el.find(".pms-in-weight").val();
				kpis.push({
					name: $el.data("row-name") || undefined,
					perspective: $el.data("perspective"),
					kra: $el.find(".pms-in-kra").val(),
					kpi_description: $el.find(".pms-in-kpi").val(),
					target_kpi: rawTarget === "" || rawTarget == null ? "" : flt(rawTarget),
					weightage: rawWeight === "" || rawWeight == null ? "" : flt(rawWeight),
				});
			});
			return { kpis };
		}
		if (stage === "Self Rating") {
			const kpis = [];
			this.$root.find(".pms-kpi-card").each((_, el) => {
				const $el = $(el);
				kpis.push({
					name: $el.data("row-name"),
					actual_achievement: $el.find(".pms-in-actual").val(),
					self_rating: $el.find(".pms-in-self-rating").val(),
					employee_justification: $el.find(".pms-in-justification").val(),
				});
			});
			const learning_requests = [];
			this.$root.find(".pms-lr-row").each((_, el) => {
				const $el = $(el);
				learning_requests.push({
					requested_by: "Employee",
					topic_or_course: $el.find(".pms-lr-topic").val(),
					where_to_learn: $el.find(".pms-lr-where").val(),
					how_to_learn: $el.find(".pms-lr-how").val(),
				});
			});
			return {
				kpis,
				custom_additional_projects: this.$root.find(".pms-in-add-projects").val(),
				learning_requests,
			};
		}
		if (stage === "Pending Review 1") {
			const kpis = [];
			this.$root.find(".pms-kpi-card").each((_, el) => {
				const $el = $(el);
				kpis.push({
					name: $el.data("row-name"),
					manager_rating: $el.find(".pms-in-mgr-rating").val(),
					manager_remarks: $el.find(".pms-in-mgr-remarks").val(),
				});
			});
			const learning_requests = [];
			this.$root.find(".pms-lr-row").each((_, el) => {
				const $el = $(el);
				learning_requests.push({
					requested_by: "1st Reporting Manager",
					topic_or_course: $el.find(".pms-lr-topic").val(),
					where_to_learn: $el.find(".pms-lr-where").val(),
					how_to_learn: $el.find(".pms-lr-how").val(),
				});
			});
			return {
				kpis,
				learning_requests,
				custom_ready_for_promotion: this.$root.find(".pms-in-promo").val(),
				custom_requested_promotion_role: this.$root.find(".pms-in-promo-role").val(),
				custom_promotion_reasons: this.$root.find(".pms-in-promo-reasons").val(),
				custom_promotion_learning_plan: this.$root.find(".pms-in-promo-plan").val(),
			};
		}
		if (stage === "Pending Review 2") {
			const kpis = [];
			this.$root.find(".pms-kpi-card").each((_, el) => {
				const $el = $(el);
				kpis.push({
					name: $el.data("row-name"),
					reviewer_rating: $el.find(".pms-in-rev-rating").val(),
					reviewer_remarks: $el.find(".pms-in-rev-remarks").val(),
				});
			});
			return {
				kpis,
				custom_reviewer_promotion_approval: this.$root.find(".pms-in-rev-promo-approval").val(),
				custom_reviewer_promotion_remarks: this.$root.find(".pms-in-rev-promo-remarks").val(),
			};
		}
		return {};
	}

	setBusy(busy) {
		this.inFlight = busy;
		this.$root.find("button").prop("disabled", busy);
	}

	saveDraft(d) {
		if (this.inFlight) return;
		this.setBusy(true);
		frappe.call({
			method: "hrms_custom.hrms_custom.page.pms_appraisal.pms_appraisal.save_pms_screen_draft",
			args: { appraisal_name: d.name, payload: JSON.stringify(this.collectPayload(d)) },
			freeze: true,
			callback: (r) => {
				this.setBusy(false);
				if (!r.exc && r.message) {
					this.data = r.message;
					frappe.show_alert({ message: __("Draft saved."), indicator: "green" });
					this.renderScreen();
				}
			},
			error: () => this.setBusy(false),
		});
	}

	runAction(d, action, payload, reason) {
		if (this.inFlight) return;
		this.setBusy(true);
		frappe.call({
			method: "hrms_custom.hrms_custom.page.pms_appraisal.pms_appraisal.run_pms_screen_action",
			args: {
				appraisal_name: d.name,
				action,
				payload: payload ? JSON.stringify(payload) : null,
				reason: reason || null,
			},
			freeze: true,
			callback: (r) => {
				this.setBusy(false);
				if (!r.exc && r.message) {
					this.viewingStepKey = null;
					this.data = r.message;
					frappe.show_alert({ message: __("Stage updated: {0}", [stageDisplayLabel(this.data.custom_pms_stage)]), indicator: "green" });
					this.renderScreen();
				}
			},
			error: () => {
				this.setBusy(false);
			},
		});
	}

	bindCommonButtons(d) {
		this.$root.on("click.pms", ".pms-btn-inbox", () => {
			this.setUrlParam("");
			this.loadInbox(this.inboxCycleFilter);
		});
		this.$root.on("click.pms", ".pms-btn-desk", () => {
			frappe.set_route("Form", "Appraisal", d.name);
		});
		this.$root.on("click.pms", ".pms-btn-report", () => {
			frappe.set_route("query-report", "Final KRA Report", { appraisal_cycle: d.appraisal_cycle });
		});
		this.$root.on("click.pms", ".pms-btn-pdf", () => {
			const url = `/api/method/frappe.utils.print_format.download_pdf?doctype=Appraisal&name=${encodeURIComponent(d.name)}&format=${encodeURIComponent("Aionion HR Appraisal Summary")}&no_letterhead=0`;
			const a = document.createElement("a");
			a.href = url;
			a.target = "_blank";
			a.rel = "noopener";
			document.body.appendChild(a);
			a.click();
			document.body.removeChild(a);
			frappe.show_alert({
				message: __("Opening Appraisal PDF download... If blocked, allow popups for this site."),
				indicator: "blue",
			});
		});

		this.$root.on("click.pms", ".pms-btn-back-current", () => {
			this.viewingStepKey = null;
			this.renderScreen();
		});

		this.$root.on("click.pms keydown.pms", ".pms-step.clickable", (e) => {
			if (e.type === "keydown" && e.key !== "Enter" && e.key !== " ") return;
			e.preventDefault();
			const $el = $(e.currentTarget);
			const isCur = String($el.data("is-current")) === "1";
			const key = $el.data("step-key");
			this.viewingStepKey = isCur ? null : key;
			this.renderScreen();
		});
	}

	updateWeightBar() {
		let total = 0;
		this.$root.find(".pms-in-weight").each((_, el) => {
			total += flt($(el).val());
		});
		total = flt(total, 2);
		const color = total === 100 ? "#16a34a" : total > 100 ? "#dc2626" : "#d97706";
		this.$root.find(".pms-total-wt").text(`${total}% / 100%`).css("color", color);
		this.$root.find(".pms-progress-fill").css({ width: `${Math.min(100, Math.max(0, total))}%`, background: color });
	}

	bindStageEvents(d) {
		this.$root.on("click.pms", ".pms-btn-save", () => this.saveDraft(d));

		this.$root.on("click.pms", ".pms-add-kpi", (e) => {
			const p = $(e.currentTarget).data("perspective");
			const snapshot = this.collectPayload(d).kpis || [];
			snapshot.push({ perspective: p, kra: "", kpi_description: "", target_kpi: "", weightage: "" });
			d.kpis = snapshot;
			this.renderScreen();
		});

		this.$root.on("click.pms", ".pms-del-kpi", (e) => {
			const $row = $(e.currentTarget).closest(".pms-kpi-row");
			$row.remove();
			this.updateWeightBar();
		});

		this.$root.on("input.pms", ".pms-in-weight", () => this.updateWeightBar());

		this.$root.on("click.pms", ".pms-add-lr", (e) => {
			const owner = $(e.currentTarget).data("owner") || "Employee";
			const $list = this.$root.find(".pms-lr-list");
			$list.find(".pms-empty").remove();
			$list.append(`
				<div class="pms-kpi-row pms-lr-row" data-owner="${esc(owner)}" style="grid-template-columns:1.2fr 1fr 1.4fr 36px;">
					<div class="pms-field"><label>${__("What to Learn / Course")}</label><input type="text" class="pms-lr-topic"></div>
					<div class="pms-field"><label>${__("Where (Platform / LMS)")}</label><input type="text" class="pms-lr-where"></div>
					<div class="pms-field"><label>${__("How / Course Details")}</label><input type="text" class="pms-lr-how"></div>
					<div><button type="button" class="btn btn-default btn-sm pms-del-lr">&times;</button></div>
				</div>
			`);
		});

		this.$root.on("click.pms", ".pms-del-lr", (e) => {
			$(e.currentTarget).closest(".pms-lr-row").remove();
		});

		this.$root.on("click.pms", ".pms-btn-submit-goals", () => {
			this.runAction(d, "submit_goals", this.collectPayload(d));
		});
		this.$root.on("click.pms", ".pms-btn-approve", () => {
			frappe.confirm(__("Approve and lock these goals? Self-Rating will open for the employee."), () => {
				this.runAction(d, "approve_goals");
			});
		});
		this.$root.on("click.pms", ".pms-btn-reject", () => {
			frappe.prompt(
				{ label: __("Rejection Note (Required)"), fieldname: "reason", fieldtype: "Small Text", reqd: 1 },
				(v) => this.runAction(d, "reject_goals", null, v.reason),
				__("Reject Goal Setting"),
				__("Reject & Notify Employee")
			);
		});
		this.$root.on("click.pms", ".pms-btn-submit-self", () => {
			const payload = this.collectPayload(d);
			const missingRating = (payload.kpis || []).some((k) => !k.self_rating);
			if (missingRating) {
				frappe.msgprint({
					title: __("Self Rating Required"),
					message: __("Please select a Self Rating (1–5) for every KPI before submitting."),
					indicator: "red",
				});
				return;
			}
			const missingJust = (payload.kpis || []).some((k) => !(k.employee_justification || "").trim());
			if (missingJust) {
				frappe.msgprint({
					title: __("Justification Required"),
					message: __("Please provide an Explanation & Justification for every KPI before submitting Self-Rating."),
					indicator: "red",
				});
				return;
			}
			this.runAction(d, "submit_self_rating", payload);
		});
		this.$root.on("change.pms", ".pms-in-promo", (e) => {
			const isYes = $(e.currentTarget).val() === "Yes";
			this.$root.find(".pms-promo-star").toggle(isYes);
			this.$root.find(".pms-promo-req-wrap").css("opacity", isYes ? "1" : "0.6");
			this.$root.find(".pms-in-promo-role, .pms-in-promo-reasons").prop("disabled", !isYes);
			if (!isYes) {
				this.$root.find(".pms-in-promo-role").val("");
				this.$root.find(".pms-in-promo-reasons").val("");
			}
		});

		this.$root.on("click.pms", ".pms-btn-submit-rev1", () => {
			const payload = this.collectPayload(d);
			const missingRemarks = (payload.kpis || []).some((k) => !(k.manager_remarks || "").trim());
			if (missingRemarks) {
				frappe.msgprint({
					title: __("Appraiser Remarks Required"),
					message: __("Please provide Appraiser Remarks for every KPI before submitting Appraiser Review."),
					indicator: "red",
				});
				return;
			}
			if (payload.custom_ready_for_promotion === "Yes") {
				if (!payload.custom_requested_promotion_role) {
					frappe.msgprint({
						title: __("Requested Role Required"),
						message: __("Please select a Requested Promotion Role (Designation)."),
						indicator: "red",
					});
					return;
				}
				if (!(payload.custom_promotion_reasons || "").trim()) {
					frappe.msgprint({
						title: __("Promotion Reasons Required"),
						message: __("Please provide Promotion Reasons when recommending promotion."),
						indicator: "red",
					});
					return;
				}
			}
			this.runAction(d, "submit_review_1", payload);
		});
		this.$root.on("click.pms", ".pms-btn-submit-rev2", () => {
			const payload = this.collectPayload(d);
			const missingRemarks = (payload.kpis || []).some((k) => !(k.reviewer_remarks || "").trim());
			if (missingRemarks) {
				frappe.msgprint({
					title: __("Reviewer Remarks Required"),
					message: __("Please provide Reviewer Remarks for every KPI before submitting Reviewer Review."),
					indicator: "red",
				});
				return;
			}
			this.runAction(d, "submit_review_2", payload);
		});
		this.$root.on("click.pms", ".pms-btn-sendback", () => {
			frappe.prompt(
				{ label: __("Remarks for Appraiser (Required)"), fieldname: "reason", fieldtype: "Small Text", reqd: 1 },
				(v) => this.runAction(d, "send_back_to_manager", null, v.reason),
				__("Send Back Review"),
				__("Send Back")
			);
		});

		this.$root.on("click.pms", ".pms-btn-save-calibration", () => {
			if (this.inFlight) return;
			const rawScore = this.$root.find(".pms-in-final-score").val();
			const score = flt(rawScore, 2);
			const remark = (this.$root.find(".pms-in-final-remark").val() || "").trim();
			if (rawScore === "" || score < 0 || score > 5) {
				frappe.msgprint({
					title: __("Invalid Final Score"),
					message: __("Final KRA Score must be between 0.00 and 5.00."),
					indicator: "red",
				});
				return;
			}
			if (!remark) {
				frappe.msgprint({
					title: __("Remark Required"),
					message: __("A remark is mandatory when calibrating the Final KRA Score."),
					indicator: "red",
				});
				return;
			}
			this.setBusy(true);
			frappe.call({
				method: "hrms_custom.hrms_custom.page.pms_appraisal.pms_appraisal.calibrate_final_rating",
				args: { appraisal_name: d.name, new_score: score, remark },
				freeze: true,
				callback: (r) => {
					this.setBusy(false);
					if (!r.exc && r.message) {
						this.data = r.message;
						frappe.show_alert({
							message: __("Final Rating saved: {0} (Grade {1})", [
								this.data.custom_final_kra_score.toFixed(2),
								this.data.custom_final_grade,
							]),
							indicator: "green",
						});
						this.renderScreen();
					}
				},
				error: () => {
					this.setBusy(false);
				},
			});
		});
	}
}
