function format_pms_slabs(target) {
	const t = flt(target);
	if (t <= 0) return "";
	const b1 = flt(t * 0.2, 2);
	const b2 = flt(t * 0.4, 2);
	const b3 = flt(t * 0.6, 2);
	const b4 = flt(t * 0.8, 2);
	return `1: 0–${b1} (≤20%) | 2: >${b1}–${b2} (21–40%) | 3: >${b2}–${b3} (41–60%) | 4: >${b3}–${b4} (61–80%) | 5: >${b4}–${t}+ (>80%)`;
}

function suggest_pms_rating(target, actual) {
	const t = flt(target);
	if (t <= 0) return "";
	const pct = (flt(actual) / t) * 100.0;
	if (pct <= 20) return "1";
	if (pct <= 40) return "2";
	if (pct <= 60) return "3";
	if (pct <= 80) return "4";
	return "5";
}

function render_pms_banner(frm, uiState = {}) {
	const rows = frm.doc.custom_pms_kpis || [];
	let total = 0;
	rows.forEach((r) => {
		total += flt(r.weightage);
	});
	total = flt(total, 2);
	const totalColor = total === 100 ? "green" : "orange";

	const deadlineHtml = uiState.deadline
		? `<div><b>Stage Deadline:</b> ${frappe.utils.escape_html(uiState.deadline)}</div>`
		: "";

	const expiredAlert =
		uiState.is_expired && !uiState.is_hr_admin
			? `<div style="margin-top:8px;padding:6px 10px;border-radius:4px;background:#FEE2E2;color:#991B1B;font-weight:600;">
				Submission Deadline Expired — This form is read-only. Please contact HR Admin for an extension.
			</div>`
			: "";

	const html = `
		<div style="padding:10px 14px;border-radius:6px;background:var(--fg-color);border:1px solid var(--border-color);margin-bottom:10px;">
			<div style="display:flex;flex-wrap:wrap;gap:16px;align-items:center;justify-content:space-between;">
				<div><b>Current Stage:</b> <span class="indicator-pill blue">${frappe.utils.escape_html(frm.doc.custom_pms_stage || "Goal Setting")}</span></div>
				${deadlineHtml}
				<div>
					<b>Weightage (Perspectives are titles only):</b>
					Total: <span style="color:${totalColor};font-weight:700;">${total}% / 100%</span>
				</div>
			</div>
			${expiredAlert}
		</div>
	`;
	frm.fields_dict.custom_pms_banner_html && frm.fields_dict.custom_pms_banner_html.$wrapper.html(html);
}

function apply_pms_field_permissions(frm, state = {}) {
	const stage = frm.doc.custom_pms_stage || "Goal Setting";
	const isActor = Boolean(state.is_active_actor);
	const isExpiredBlocked = Boolean(state.is_expired && !state.is_hr_admin);
	const canAct = isActor && !isExpiredBlocked;

	const isGoalStage = ["Goal Setting", "Goal Rejected"].includes(stage);
	const isSelfStage = stage === "Self Rating";
	const isRev1Stage = stage === "Pending Review 1";
	const isRev2Stage = stage === "Pending Review 2";

	const showSelf = ["Self Rating", "Pending Review 1", "Pending Review 2", "Final Calibration", "Completed"].includes(stage);
	const showRev1 = ["Pending Review 1", "Pending Review 2", "Final Calibration", "Completed"].includes(stage);
	const showRev2 = ["Pending Review 2", "Final Calibration", "Completed"].includes(stage);

	const canEditGoals = canAct && isGoalStage && !cint(frm.doc.custom_goals_locked);
	const canEditSelf = canAct && isSelfStage;
	const canEditRev1 = canAct && isRev1Stage;
	const canEditRev2 = canAct && isRev2Stage;

	const grid = frm.fields_dict.custom_pms_kpis && frm.fields_dict.custom_pms_kpis.grid;
	if (!grid) return;

	// Lock row addition/deletion outside Goal Setting / Goal Rejected
	grid.cannot_add_rows = !canEditGoals;
	grid.cannot_delete_rows = !canEditGoals;
	frm.set_df_property("custom_pms_kpis", "cannot_add_rows", !canEditGoals);
	frm.set_df_property("custom_pms_kpis", "cannot_delete_rows", !canEditGoals);

	const goalFields = ["perspective", "kra", "kpi_description", "target_kpi", "weightage"];
	const selfFields = ["actual_achievement", "self_rating", "employee_justification"];
	const rev1Fields = ["manager_rating", "manager_remarks"];
	const rev2Fields = ["reviewer_rating", "reviewer_remarks"];

	goalFields.forEach((f) => {
		grid.update_docfield_property(f, "read_only", canEditGoals ? 0 : 1);
	});

	// Rating Slabs helper visible from Self Rating onward
	grid.update_docfield_property("rating_slabs_info", "hidden", showSelf ? 0 : 1);

	// Self Rating section & fields
	grid.update_docfield_property("section_break_self", "hidden", showSelf ? 0 : 1);
	grid.update_docfield_property("weighted_self_score", "hidden", showSelf ? 0 : 1);
	selfFields.forEach((f) => {
		grid.update_docfield_property(f, "hidden", showSelf ? 0 : 1);
		grid.update_docfield_property(f, "read_only", canEditSelf ? 0 : 1);
	});

	// 1st Reporting Review section & fields
	grid.update_docfield_property("section_break_manager", "hidden", showRev1 ? 0 : 1);
	grid.update_docfield_property("weighted_manager_score", "hidden", showRev1 ? 0 : 1);
	grid.update_docfield_property("rating_gap", "hidden", showRev1 ? 0 : 1);
	rev1Fields.forEach((f) => {
		grid.update_docfield_property(f, "hidden", showRev1 ? 0 : 1);
		grid.update_docfield_property(f, "read_only", canEditRev1 ? 0 : 1);
	});

	// 2nd Reporting Review section & fields
	grid.update_docfield_property("section_break_reviewer", "hidden", showRev2 ? 0 : 1);
	grid.update_docfield_property("weighted_reviewer_score", "hidden", showRev2 ? 0 : 1);
	rev2Fields.forEach((f) => {
		grid.update_docfield_property(f, "hidden", showRev2 ? 0 : 1);
		grid.update_docfield_property(f, "read_only", canEditRev2 ? 0 : 1);
	});

	// Show inline grid rating columns ONLY once that stage begins
	grid.update_docfield_property("self_rating", "in_list_view", showSelf ? 1 : 0);
	grid.update_docfield_property("manager_rating", "in_list_view", showRev1 ? 1 : 0);

	// Rebuild grid header/columns cleanly
	grid.visible_columns = null;
	grid.setup_visible_columns();
	grid.refresh();

	// Also enforce stage/actor locks on parent-level Self-Rating & Promotion fields
	frm.set_df_property("custom_additional_projects", "read_only", canEditSelf ? 0 : 1);
	frm.set_df_property("custom_learning_requests", "read_only", canEditSelf || canEditRev1 ? 0 : 1);

	[
		"custom_ready_for_promotion",
		"custom_requested_promotion_role",
		"custom_promotion_reasons",
		"custom_promotion_learning_plan",
	].forEach((f) => frm.set_df_property(f, "read_only", canEditRev1 ? 0 : 1));

	["custom_reviewer_promotion_approval", "custom_reviewer_promotion_remarks"].forEach((f) =>
		frm.set_df_property(f, "read_only", canEditRev2 ? 0 : 1)
	);
}

frappe.ui.form.on("Appraisal", {
	refresh(frm) {
		if (!frm.doc.custom_pms_enabled) return;

		// Hide legacy View Goals button
		frm.remove_custom_button(__("View Goals"));
		render_pms_banner(frm);
		// Immediately hide/lock future-stage fields before async state call returns
		apply_pms_field_permissions(frm, { is_active_actor: false });
		if (frm.is_new()) return;

		frm.add_custom_button(__("Open Dedicated PMS Screen"), () => {
			window.location.href = `/desk/pms-appraisal?appraisal=${encodeURIComponent(frm.doc.name)}`;
		}).addClass("btn-primary");

		if (["Final Calibration", "Completed"].includes(frm.doc.custom_pms_stage)) {
			frm.add_custom_button(__("Download Appraisal PDF"), () => {
				const url = `/api/method/frappe.utils.print_format.download_pdf?doctype=${encodeURIComponent(frm.doc.doctype)}&name=${encodeURIComponent(frm.doc.name)}&format=${encodeURIComponent("Aionion HR Appraisal Summary")}&no_letterhead=0`;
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

		frm.call({
			method: "get_pms_ui_state",
			doc: frm.doc,
			callback(r) {
				const state = r.message || {};
				render_pms_banner(frm, state);
				apply_pms_field_permissions(frm, state);

				if (state.is_expired && !state.is_hr_admin) {
					frm.set_read_only();
					return;
				}
				if (!state.is_active_actor) return;

				const stage = frm.doc.custom_pms_stage;

				// Screen 2 -> Screen 3
				if (["Goal Setting", "Goal Rejected"].includes(stage)) {
					frm.add_custom_button(__("Submit Goals for Approval"), () => {
						frm.save().then(() => {
							frm.call({
								method: "submit_goals",
								doc: frm.doc,
								freeze: true,
								callback() {
									frm.reload_doc();
								},
							});
						});
					}).addClass("btn-primary");
				}

				// Screen 3 -> Screen 4 or Reject back to Screen 2
				if (stage === "Pending Goal Approval") {
					frm.add_custom_button(__("Approve Goals"), () => {
						frappe.confirm(__("Approve and lock these goals? Self-rating will open for the employee."), () => {
							frm.call({
								method: "approve_goals",
								doc: frm.doc,
								freeze: true,
								callback() {
									frm.reload_doc();
								},
							});
						});
					}).addClass("btn-primary");

					frm.add_custom_button(__("Reject Goals"), () => {
						frappe.prompt(
							{
								label: __("Rejection Note (Required)"),
								fieldname: "reason",
								fieldtype: "Small Text",
								reqd: 1,
							},
							(values) => {
								frm.call({
									method: "reject_goals",
									doc: frm.doc,
									args: { reason: values.reason },
									freeze: true,
									callback() {
										frm.reload_doc();
									},
								});
							},
							__("Reject Goal Setting"),
							__("Reject & Notify Employee")
						);
					}).addClass("btn-danger");
				}

				// Screen 4 -> Screen 5
				if (stage === "Self Rating") {
					frm.add_custom_button(__("Submit Self-Rating"), () => {
						frm.save().then(() => {
							frm.call({
								method: "submit_self_rating",
								doc: frm.doc,
								freeze: true,
								callback() {
									frm.reload_doc();
								},
							});
						});
					}).addClass("btn-primary");
				}

				// Screen 5 -> Screen 6
				if (stage === "Pending Review 1") {
					frm.add_custom_button(__("Submit Review 1"), () => {
						frm.save().then(() => {
							frm.call({
								method: "submit_review_1",
								doc: frm.doc,
								freeze: true,
								callback() {
									frm.reload_doc();
								},
							});
						});
					}).addClass("btn-primary");
				}

				// Screen 6 -> Screen 7 or Send Back to Screen 5
				if (stage === "Pending Review 2") {
					frm.add_custom_button(__("Submit Review 2 (Finalize)"), () => {
						frm.save().then(() => {
							frm.call({
								method: "submit_review_2",
								doc: frm.doc,
								freeze: true,
								callback() {
									frm.reload_doc();
								},
							});
						});
					}).addClass("btn-primary");

					frm.add_custom_button(__("Send Back to 1st Reviewer"), () => {
						frappe.prompt(
							{
								label: __("Remarks for 1st Reviewer"),
								fieldname: "reason",
								fieldtype: "Small Text",
								reqd: 1,
							},
							(values) => {
								frm.call({
									method: "send_back_to_manager",
									doc: frm.doc,
									args: { reason: values.reason },
									freeze: true,
									callback() {
										frm.reload_doc();
									},
								});
							},
							__("Send Back Review"),
							__("Send Back")
						);
					});
				}
			},
		});
	},
});

frappe.ui.form.on("PMS KPI Row", {
	target_kpi(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		frappe.model.set_value(cdt, cdn, "rating_slabs_info", format_pms_slabs(row.target_kpi));
	},
	actual_achievement(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.target_kpi > 0) {
			const suggested =
				row.actual_achievement === "" || row.actual_achievement == null
					? ""
					: suggest_pms_rating(row.target_kpi, row.actual_achievement);
			frappe.model.set_value(cdt, cdn, "self_rating", suggested);
		}
	},
	weightage(frm) {
		render_pms_banner(frm);
	},
	custom_pms_kpis_remove(frm) {
		render_pms_banner(frm);
	},
});
