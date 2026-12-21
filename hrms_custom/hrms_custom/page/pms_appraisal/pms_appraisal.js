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
	{ key: "rev1", num: 4, title: "Review 1", stages: ["Pending Review 1"] },
	{ key: "rev2", num: 5, title: "Review 2", stages: ["Pending Review 2"] },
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

function renderSlabGrid(target, activeRating) {
	const t = flt(target);
	if (t <= 0) return "";
	const fmt = (n) => {
		const v = flt(n, 2);
		return Number.isInteger(v) ? String(v) : String(v);
	};
	const b1 = flt(t * 0.2, 2);
	const b2 = flt(t * 0.4, 2);
	const b3 = flt(t * 0.6, 2);
	const b4 = flt(t * 0.8, 2);
	const bands = [
		{ num: "1", range: `0 – ${fmt(b1)}`, pct: "≤ 20%" },
		{ num: "2", range: `>${fmt(b1)} – ${fmt(b2)}`, pct: "21 – 40%" },
		{ num: "3", range: `>${fmt(b2)} – ${fmt(b3)}`, pct: "41 – 60%" },
		{ num: "4", range: `>${fmt(b3)} – ${fmt(b4)}`, pct: "61 – 80%" },
		{ num: "5", range: `>${fmt(b4)} – ${fmt(t)}+`, pct: "> 80%" },
	];
	const items = bands
		.map((b) => {
			const isActive = String(activeRating || "") === b.num ? " active" : "";
			return `
				<div class="pms-slab-item s${b.num}${isActive}" data-rating="${b.num}">
					<span class="pms-slab-num">${b.num}</span>
					<div class="pms-slab-range">${esc(b.range)}</div>
					<div class="pms-slab-pct">${esc(b.pct)}</div>
				</div>`;
		})
		.join("");
	return `
		<div class="pms-slab-box">
			<div class="pms-slab-label">${__("Rating Slabs (1–5)")}</div>
			<div class="pms-slab-grid">${items}</div>
		</div>`;
}

function suggestRating(target, actual) {
	const t = flt(target);
	if (t <= 0 || actual === "" || actual == null) return "";
	const pct = (flt(actual) / t) * 100.0;
	if (pct <= 20) return "1";
	if (pct <= 40) return "2";
	if (pct <= 60) return "3";
	if (pct <= 80) return "4";
	return "5";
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
			this.loadInbox();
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
			this.loadInbox();
		});
	}

	loadInbox() {
		this.page.set_title(__("PMS Appraisal — My Tasks"));
		this.page.clear_primary_action();
		this.page.clear_inner_toolbar();
		this.showLoading(__("Loading your PMS tasks..."));

		frappe.call({
			method: "hrms_custom.hrms_custom.page.pms_appraisal.pms_appraisal.get_my_pms_tasks",
			callback: (r) => {
				if (r.exc || !r.message) {
					this.showError(__("Unable to load PMS tasks."), () => this.loadInbox());
					return;
				}
				this.renderInbox(r.message);
			},
			error: () => this.showError(__("Unable to load PMS tasks. Please retry."), () => this.loadInbox()),
		});
	}

	renderInboxBucket(title, rows, emptyText) {
		if (!rows.length) {
			return `
				<div class="pms-card">
					<h4 style="margin:0 0 8px;color:#0f2942;font-weight:700;">${esc(title)} (0)</h4>
					<div class="pms-empty">${esc(emptyText)}</div>
				</div>
			`;
		}
		const body = rows
			.map((row) => {
				const stageCls = row.stage === "Completed" ? "success" : row.is_expired ? "danger" : "muted";
				const actionBadge = row.needs_my_action ? ` <span class="pms-pill warn">${__("Action Needed")}</span>` : "";
				const scoreTxt = row.final_score != null ? `${row.final_score.toFixed(2)}${row.final_grade ? ` (${esc(row.final_grade)})` : ""}` : "-";
				return `
					<tr>
						<td><b>${esc(row.employee_name)}</b><br><span class="text-muted">${esc(row.employee)}</span></td>
						<td>${esc(row.appraisal_cycle)}</td>
						<td><span class="pms-pill ${stageCls}">${esc(row.stage)}</span>${actionBadge}</td>
						<td>${row.deadline ? esc(row.deadline) : "-"}</td>
						<td>${scoreTxt}</td>
						<td><button type="button" class="btn btn-primary btn-xs pms-open-apr" data-name="${esc(row.name)}">${__("Open")}</button></td>
					</tr>
				`;
			})
			.join("");
		return `
			<div class="pms-card">
				<h4 style="margin:0 0 10px;color:#0f2942;font-weight:700;">${esc(title)} (${rows.length})</h4>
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
		const teamLabel = res.is_hr_admin ? __("All Employee Appraisals (View-Only)") : __("My Team Appraisals");
		const html = `
			${this.renderInboxBucket(__("My Own Appraisal"), res.my_own || [], __("No own appraisals found."))}
			${this.renderInboxBucket(__("Action Needed by Me"), res.action_needed || [], __("No pending team actions right now."))}
			${this.renderInboxBucket(teamLabel, res.team_or_all || [], __("No team appraisals to display."))}
		`;
		this.$root.html(html);
		this.$root.find(".pms-open-apr").on("click", (e) => {
			const name = $(e.currentTarget).data("name");
			this.setUrlParam(name);
			this.loadAppraisal(name);
		});
	}

	loadAppraisal(name) {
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

			if (isCompleted || idx < curIdx) {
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

			return `
				<div class="pms-step ${cls}" title="Stage ${s.num}: ${esc(s.title)}">
					<div class="pms-step-circle" aria-hidden="true">${icon}</div>
					<div class="pms-step-meta">
						<div class="pms-step-kicker">${__("Stage {0}", [s.num])}</div>
						<div class="pms-step-name">${esc(s.title)}</div>
						${subText}
					</div>
				</div>`;
		}).join("");

		const badges = [`<span class="pms-pill">${esc(d.custom_pms_stage)}</span>`];
		if (st.deadline) {
			badges.push(`<span class="pms-pill ${st.is_expired ? "danger" : "warn"}">${__("Deadline")}: ${esc(st.deadline)}</span>`);
		}
		if (st.is_hr_view_only) {
			badges.push(`<span class="pms-pill muted">${__("View-Only (HR Admin)")}</span>`);
		}

		const alerts = [];
		if (st.is_expired && st.is_assigned_actor) {
			alerts.push(`<div class="pms-alert danger">${__("Submission deadline expired — this screen is read-only. Please contact HR Admin for an extension.")}</div>`);
		}
		if (d.custom_goal_rejection_reason && ["Goal Rejected", "Pending Review 1"].includes(d.custom_pms_stage)) {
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
					<div><div class="pms-meta-label">${__("1st Reviewer")}</div>${esc(d.custom_first_reporting_display)}</div>
					<div><div class="pms-meta-label">${__("2nd Reviewer")}</div>${esc(d.custom_second_reporting_display)}</div>
					<div><div class="pms-meta-label">${__("Leadership (Final Report Editor)")}</div>${esc(d.custom_leadership_approver_display)}</div>
				</div>
			</div>
			${alerts.join("")}
		`;
	}

	renderScreen() {
		try {
			const d = this.data;
			const stage = d.custom_pms_stage;
			let body = "";

			if (stage === "Goal Setting" || stage === "Goal Rejected") {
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
				body = this.renderScreen78Summary(d);
			}

			this.$root.html(this.renderHeaderAndStepper(d) + body);
			this.bindCommonButtons(d);
			this.bindStageEvents(d);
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
						<div class="pms-kpi-row" data-row-idx="${r._ui_idx}" data-row-name="${esc(r.name || "")}" data-perspective="${esc(p)}">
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
								<input type="number" step="any" min="0" class="pms-in-target" value="${esc(r.target_kpi || "")}" ${canEdit ? "" : "disabled"}>
							</div>
							<div class="pms-field">
								<label>${__("Weightage (%)")}</label>
								<input type="number" step="any" min="0" max="100" class="pms-in-weight" value="${esc(r.weightage || "")}" ${canEdit ? "" : "disabled"}>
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
				<div><b>${__("Overall Weightage (Perspectives are titles only)")}:</b> <span class="pms-total-wt" style="color:${barColor};font-weight:700;">${total}% / 100%</span></div>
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
						<div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;">
							<div><b>${esc(r.kra)}</b> &mdash; ${esc(r.kpi_description)}</div>
							<div><span class="pms-pill muted">${__("Target")}: ${esc(r.target_kpi)}</span> <span class="pms-pill muted">${__("Weight")}: ${esc(r.weightage)}%</span></div>
						</div>
						${renderSlabGrid(r.target_kpi, r.self_rating)}
						<div class="pms-cols-3">
							<div class="pms-field">
								<label>${__("Actual Achievement")} *</label>
								<input type="number" step="any" min="0" required class="pms-in-actual" value="${r.actual_achievement != null ? esc(r.actual_achievement) : ""}" ${canEdit ? "" : "disabled"}>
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
							<span class="text-muted">${__("Every KPI requires Actual Achievement, a 1–5 Self Rating, and an Explanation & Justification.")}</span>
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
									<label>${__("1st Reporting Rating (1–5)")} *</label>
									<select class="pms-in-mgr-rating" ${canEdit ? "" : "disabled"}>${ratingOptions(r.manager_rating)}</select>
								</div>
								<div class="pms-field">
									<label>${__("1st Reporting Remarks")} *</label>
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
					<h3 class="pms-perspective-title">${__("Manager Recommended Courses")}</h3>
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
				<h3 class="pms-perspective-title" style="margin-bottom:10px;">${__("Promotion Recommendation (1st Reporting)")}</h3>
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
							<span class="text-muted">${d.custom_second_reporting ? __("Submitting routes this appraisal to 2nd Reviewer.") : __("No 2nd Reviewer assigned — your rating will become the Final Rating.")}</span>
							<div style="display:flex;gap:8px;">
								<button type="button" class="btn btn-default pms-btn-save">${__("Save Draft")}</button>
								<button type="button" class="btn btn-primary pms-btn-submit-rev1">${__("Submit Review 1")}</button>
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
							<div><span class="pms-pill muted">${__("Wt")}: ${esc(r.weightage)}%</span> <span class="pms-pill ${flt(r.rating_gap) !== 0 ? "warn" : "muted"}">${__("Gap (Mgr - Self)")}: ${esc(r.rating_gap)}</span></div>
						</div>
						<div class="pms-cols-3">
							<div class="pms-readonly-box"><b>${__("Self")}: ${esc(r.self_rating || "-")}</b><br>${esc(r.employee_justification || "-")}</div>
							<div class="pms-readonly-box"><b>${__("1st Reviewer")}: ${esc(r.manager_rating || "-")}</b><br>${esc(r.manager_remarks || "-")}</div>
							<div>
								<div class="pms-field"><label>${__("2nd Reporting Rating (1–5)")} *</label><select class="pms-in-rev-rating" ${canEdit ? "" : "disabled"}>${ratingOptions(r.reviewer_rating)}</select></div>
								<div class="pms-field" style="margin-top:6px;"><label>${__("2nd Reporting Remarks")} *</label><textarea class="pms-in-rev-remarks" required placeholder="${__("Mandatory remarks for this rating")}" ${canEdit ? "" : "disabled"}>${esc(r.reviewer_remarks)}</textarea></div>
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
						<h3 class="pms-perspective-title" style="margin-bottom:8px;">${__("Promotion Approval (2nd Reporting)")}</h3>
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
								<label>${__("2nd Reporting Promotion Remarks")}</label>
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
							<button type="button" class="btn btn-danger pms-btn-sendback">${__("Send Back to 1st Reviewer")}</button>
							<div style="display:flex;gap:8px;">
								<button type="button" class="btn btn-default pms-btn-save">${__("Save Draft")}</button>
								<button type="button" class="btn btn-primary pms-btn-submit-rev2">${__("Submit Review 2 (Finalize)")}</button>
							</div>
						</div>`
					: ""
			}
		`;
	}

	renderScreen78Summary(d) {
		const calBanner = d.custom_final_edited_by
			? `<div class="pms-alert warn"><b>${__("Leadership Calibration Applied")}:</b> ${__("Edited by")} <b>${esc(d.custom_final_edited_by)}</b><br><b>${__("Remark")}:</b> ${esc(d.custom_final_edit_remark || "-")}</div>`
			: "";
		const canCalibrate = Boolean(d.state && d.state.can_calibrate);
		const sourceLabel = d.custom_second_reporting
			? __("Auto-fetched from 2nd Reviewer rating.")
			: __("Auto-fetched from 1st Reviewer rating (no 2nd Reviewer assigned).");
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
				<div class="pms-score-tile"><div class="pms-meta-label">${__("1st Reviewer")}</div><div class="pms-score-val">${d.custom_manager_kra_score.toFixed(2)}</div></div>
				<div class="pms-score-tile"><div class="pms-meta-label">${__("2nd Reviewer")}</div><div class="pms-score-val">${d.custom_reviewer_kra_score.toFixed(2)}</div></div>
				<div class="pms-score-tile final"><div class="pms-meta-label">${__("Final KRA Score")}</div><div class="pms-score-val">${d.custom_final_kra_score.toFixed(2)}</div></div>
				<div class="pms-score-tile final"><div class="pms-meta-label">${__("Final Grade")}</div><div class="pms-score-val">${esc(d.custom_final_grade || "-")}</div></div>
			</div>
			${calBanner}
			${calibrateCard}
			<div class="pms-card" style="overflow-x:auto;">
				<h3 class="pms-perspective-title" style="margin-bottom:10px;">${__("KRA & KPI Summary")}</h3>
				<table class="pms-table">
					<thead><tr><th>${__("Perspective")}</th><th>${__("KRA / KPI")}</th><th>${__("Target")}</th><th>${__("Wt%")}</th><th>${__("Self")}</th><th>${__("1st Rev")}</th><th>${__("2nd Rev")}</th></tr></thead>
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
				kpis.push({
					name: $el.data("row-name") || undefined,
					perspective: $el.data("perspective"),
					kra: $el.find(".pms-in-kra").val(),
					kpi_description: $el.find(".pms-in-kpi").val(),
					target_kpi: flt($el.find(".pms-in-target").val()),
					weightage: flt($el.find(".pms-in-weight").val()),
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
					this.data = r.message;
					frappe.show_alert({ message: __("Stage updated: {0}", [this.data.custom_pms_stage]), indicator: "green" });
					this.renderScreen();
				} else {
					this.loadAppraisal(d.name);
				}
			},
			error: () => {
				this.setBusy(false);
				this.loadAppraisal(d.name);
			},
		});
	}

	bindCommonButtons(d) {
		this.$root.find(".pms-btn-inbox").on("click", () => {
			this.setUrlParam("");
			this.loadInbox();
		});
		this.$root.find(".pms-btn-desk").on("click", () => {
			frappe.set_route("Form", "Appraisal", d.name);
		});
		this.$root.find(".pms-btn-report").on("click", () => {
			frappe.set_route("query-report", "Final KRA Report", { appraisal_cycle: d.appraisal_cycle });
		});
		this.$root.find(".pms-btn-pdf").on("click", () => {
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
		this.$root.find(".pms-btn-save").on("click", () => this.saveDraft(d));

		this.$root.find(".pms-add-kpi").on("click", (e) => {
			const p = $(e.currentTarget).data("perspective");
			const snapshot = this.collectPayload(d).kpis || [];
			snapshot.push({ perspective: p, kra: "", kpi_description: "", target_kpi: "", weightage: "" });
			d.kpis = snapshot;
			this.renderScreen();
		});

		this.$root.find(".pms-del-kpi").on("click", (e) => {
			const $row = $(e.currentTarget).closest(".pms-kpi-row");
			$row.remove();
			this.updateWeightBar();
		});

		this.$root.on("input", ".pms-in-weight", () => this.updateWeightBar());

		this.$root.find(".pms-in-actual").on("input change", (e) => {
			const $card = $(e.currentTarget).closest(".pms-kpi-card");
			const rowName = $card.data("row-name");
			const rowObj = (d.kpis || []).find((r) => r.name === rowName);
			if (!rowObj) return;
			const rawVal = $(e.currentTarget).val();
			const $sel = $card.find(".pms-in-self-rating");
			const suggested = rawVal === "" || rawVal == null ? "" : suggestRating(rowObj.target_kpi, rawVal);
			$sel.val(suggested);
			$card.find(".pms-slab-item").removeClass("active");
			if (suggested) {
				$card.find(`.pms-slab-item[data-rating="${suggested}"]`).addClass("active");
			}
		});

		this.$root.find(".pms-in-self-rating").on("change", (e) => {
			const $card = $(e.currentTarget).closest(".pms-kpi-card");
			const val = $(e.currentTarget).val();
			$card.find(".pms-slab-item").removeClass("active");
			if (val) {
				$card.find(`.pms-slab-item[data-rating="${val}"]`).addClass("active");
			}
		});

		this.$root.find(".pms-add-lr").on("click", (e) => {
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

		this.$root.on("click", ".pms-del-lr", (e) => {
			$(e.currentTarget).closest(".pms-lr-row").remove();
		});

		this.$root.find(".pms-btn-submit-goals").on("click", () => {
			this.runAction(d, "submit_goals", this.collectPayload(d));
		});
		this.$root.find(".pms-btn-approve").on("click", () => {
			frappe.confirm(__("Approve and lock these goals? Self-Rating will open for the employee."), () => {
				this.runAction(d, "approve_goals");
			});
		});
		this.$root.find(".pms-btn-reject").on("click", () => {
			frappe.prompt(
				{ label: __("Rejection Note (Required)"), fieldname: "reason", fieldtype: "Small Text", reqd: 1 },
				(v) => this.runAction(d, "reject_goals", null, v.reason),
				__("Reject Goal Setting"),
				__("Reject & Notify Employee")
			);
		});
		this.$root.find(".pms-btn-submit-self").on("click", () => {
			const payload = this.collectPayload(d);
			const missingActual = (payload.kpis || []).some((k) => k.actual_achievement === "" || k.actual_achievement == null);
			if (missingActual) {
				frappe.msgprint({
					title: __("Actual Achievement Required"),
					message: __("Please enter Actual Achievement for every KPI before submitting Self-Rating."),
					indicator: "red",
				});
				return;
			}
			this.runAction(d, "submit_self_rating", payload);
		});
		this.$root.find(".pms-in-promo").on("change", (e) => {
			const isYes = $(e.currentTarget).val() === "Yes";
			this.$root.find(".pms-promo-star").toggle(isYes);
			this.$root.find(".pms-promo-req-wrap").css("opacity", isYes ? "1" : "0.6");
			this.$root.find(".pms-in-promo-role, .pms-in-promo-reasons").prop("disabled", !isYes);
			if (!isYes) {
				this.$root.find(".pms-in-promo-role").val("");
				this.$root.find(".pms-in-promo-reasons").val("");
			}
		});

		this.$root.find(".pms-btn-submit-rev1").on("click", () => {
			const payload = this.collectPayload(d);
			const missingRemarks = (payload.kpis || []).some((k) => !(k.manager_remarks || "").trim());
			if (missingRemarks) {
				frappe.msgprint({
					title: __("1st Reporting Remarks Required"),
					message: __("Please provide 1st Reporting Remarks for every KPI before submitting Review 1."),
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
		this.$root.find(".pms-btn-submit-rev2").on("click", () => {
			const payload = this.collectPayload(d);
			const missingRemarks = (payload.kpis || []).some((k) => !(k.reviewer_remarks || "").trim());
			if (missingRemarks) {
				frappe.msgprint({
					title: __("2nd Reporting Remarks Required"),
					message: __("Please provide 2nd Reporting Remarks for every KPI before submitting Review 2."),
					indicator: "red",
				});
				return;
			}
			this.runAction(d, "submit_review_2", payload);
		});
		this.$root.find(".pms-btn-sendback").on("click", () => {
			frappe.prompt(
				{ label: __("Remarks for 1st Reviewer (Required)"), fieldname: "reason", fieldtype: "Small Text", reqd: 1 },
				(v) => this.runAction(d, "send_back_to_manager", null, v.reason),
				__("Send Back Review"),
				__("Send Back")
			);
		});

		this.$root.find(".pms-btn-save-calibration").on("click", () => {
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
					} else {
						this.loadAppraisal(d.name);
					}
				},
				error: () => {
					this.setBusy(false);
					this.loadAppraisal(d.name);
				},
			});
		});
	}
}
