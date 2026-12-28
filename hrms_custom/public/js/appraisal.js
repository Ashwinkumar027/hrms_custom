const PMS_EXT_DEADLINE_FIELDS = [
	["custom_ext_goal_setting_deadline", "custom_goal_setting_deadline"],
	["custom_ext_goal_approval_deadline", "custom_goal_approval_deadline"],
	["custom_ext_self_rating_deadline", "custom_self_rating_deadline"],
	["custom_ext_review_1_deadline", "custom_review_1_deadline"],
	["custom_ext_review_2_deadline", "custom_review_2_deadline"],
	["custom_ext_final_report_edit_deadline", "custom_final_report_edit_deadline"],
];

const PMS_APR_CAL_ICON_SVG = `
	<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:block;">
		<rect x="3" y="4" width="18" height="18" rx="2" ry="2"></rect>
		<line x1="16" y1="2" x2="16" y2="6"></line>
		<line x1="8" y1="2" x2="8" y2="6"></line>
		<line x1="3" y1="10" x2="21" y2="10"></line>
	</svg>`;

function attach_ext_deadline_icons(frm) {
	PMS_EXT_DEADLINE_FIELDS.forEach(([fname]) => {
		const field = frm.fields_dict && frm.fields_dict[fname];
		if (!field || !field.$wrapper) return;
		const $input = field.$wrapper.find("input");
		if (!$input.length) return;
		const $parent = $input.parent();
		if ($parent.find(".pms-cal-icon").length) return;
		$parent.css("position", "relative");
		$input.css("padding-right", "30px");
		const $icon = $(
			`<span class="pms-cal-icon" title="${__("Pick date")}" style="position:absolute;right:8px;top:50%;transform:translateY(-50%);color:#64748b;cursor:pointer;display:flex;align-items:center;z-index:2;">${PMS_APR_CAL_ICON_SVG}</span>`
		);
		$icon.on("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			$input.trigger("focus").trigger("click");
		});
		$parent.append($icon);
	});
}

function load_cycle_base_deadlines(frm) {
	frm._pms_cycle_deadlines = {};
	if (!frm.doc.appraisal_cycle) return;
	frappe.db
		.get_value(
			"Appraisal Cycle",
			frm.doc.appraisal_cycle,
			PMS_EXT_DEADLINE_FIELDS.map((p) => p[1])
		)
		.then((r) => {
			if (r && r.message) {
				frm._pms_cycle_deadlines = r.message;
			}
		});
}

function snapshot_ext_deadlines(frm) {
	frm._pms_prev_ext = {};
	PMS_EXT_DEADLINE_FIELDS.forEach(([f]) => {
		frm._pms_prev_ext[f] = frm.doc[f] || "";
	});
}

function cascade_ext_deadline(frm, changed_field) {
	if (frm._shifting_ext_deadlines) return;
	if (!frm._pms_prev_ext) snapshot_ext_deadlines(frm);
	const pair = PMS_EXT_DEADLINE_FIELDS.find((p) => p[0] === changed_field);
	if (!pair) return;

	const cycle_field = pair[1];
	const base_cycle = (frm._pms_cycle_deadlines && frm._pms_cycle_deadlines[cycle_field]) || "";
	const old_val = frm._pms_prev_ext[changed_field] || base_cycle;
	const new_val = frm.doc[changed_field];
	frm._pms_prev_ext[changed_field] = new_val || "";

	if (!old_val || !new_val) return;
	const delta = frappe.datetime.get_diff(new_val, old_val);
	if (delta <= 0) return;

	const idx = PMS_EXT_DEADLINE_FIELDS.findIndex((p) => p[0] === changed_field);
	frm._shifting_ext_deadlines = true;
	const updates = {};
	let shifted = 0;

	for (let i = idx + 1; i < PMS_EXT_DEADLINE_FIELDS.length; i++) {
		const [ext_f, cyc_f] = PMS_EXT_DEADLINE_FIELDS[i];
		const base = frm.doc[ext_f] || (frm._pms_cycle_deadlines && frm._pms_cycle_deadlines[cyc_f]);
		if (!base) continue;
		const next_date = frappe.datetime.add_days(base, delta);
		updates[ext_f] = next_date;
		frm._pms_prev_ext[ext_f] = next_date;
		shifted++;
	}

	const done = () => {
		frm._shifting_ext_deadlines = false;
		if (shifted > 0) {
			frappe.show_alert({
				message: __("Shifted {0} following extended deadline(s) forward by +{1} day(s).", [shifted, delta]),
				indicator: "blue",
			});
		}
	};

	if (shifted > 0) {
		frm.set_value(updates).then(done, done);
	} else {
		done();
	}
}

function pms_stage_label(stage) {
	if (stage === "Pending Review 1") return __("Appraiser Review");
	if (stage === "Pending Review 2") return __("Reviewer Review");
	return __(stage || "Goal Setting");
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
		? `<div><b>${__("Stage Deadline")}:</b> ${frappe.utils.escape_html(uiState.deadline)}</div>`
		: "";

	const expiredAlert =
		uiState.is_expired && !uiState.is_hr_admin
			? `<div style="margin-top:8px;padding:6px 10px;border-radius:4px;background:#FEE2E2;color:#991B1B;font-weight:600;">
				${__("Submission Deadline Expired — This form is read-only. Please contact HR Admin for an extension.")}
			</div>`
			: "";

	const html = `
		<div style="padding:10px 14px;border-radius:6px;background:var(--fg-color);border:1px solid var(--border-color);margin-bottom:10px;">
			<div style="display:flex;flex-wrap:wrap;gap:16px;align-items:center;justify-content:space-between;">
				<div><b>${__("Current Stage")}:</b> <span class="indicator-pill blue">${frappe.utils.escape_html(pms_stage_label(frm.doc.custom_pms_stage))}</span></div>
				${deadlineHtml}
				<div>
					<b>${__("Total Weightage")}:</b>
					<span style="color:${totalColor};font-weight:700;">${total}% / 100%</span>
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

	// Always hide divided KPI rating slabs
	grid.update_docfield_property("rating_slabs_info", "hidden", 1);

	grid.update_docfield_property("section_break_self", "hidden", showSelf ? 0 : 1);
	grid.update_docfield_property("weighted_self_score", "hidden", showSelf ? 0 : 1);
	selfFields.forEach((f) => {
		grid.update_docfield_property(f, "hidden", showSelf ? 0 : 1);
		grid.update_docfield_property(f, "read_only", canEditSelf ? 0 : 1);
	});

	grid.update_docfield_property("section_break_manager", "hidden", showRev1 ? 0 : 1);
	grid.update_docfield_property("weighted_manager_score", "hidden", showRev1 ? 0 : 1);
	grid.update_docfield_property("rating_gap", "hidden", showRev1 ? 0 : 1);
	rev1Fields.forEach((f) => {
		grid.update_docfield_property(f, "hidden", showRev1 ? 0 : 1);
		grid.update_docfield_property(f, "read_only", canEditRev1 ? 0 : 1);
	});

	grid.update_docfield_property("section_break_reviewer", "hidden", showRev2 ? 0 : 1);
	grid.update_docfield_property("weighted_reviewer_score", "hidden", showRev2 ? 0 : 1);
	rev2Fields.forEach((f) => {
		grid.update_docfield_property(f, "hidden", showRev2 ? 0 : 1);
		grid.update_docfield_property(f, "read_only", canEditRev2 ? 0 : 1);
	});

	grid.update_docfield_property("self_rating", "in_list_view", showSelf ? 1 : 0);
	grid.update_docfield_property("manager_rating", "in_list_view", showRev1 ? 1 : 0);

	grid.visible_columns = null;
	grid.setup_visible_columns();
	grid.refresh();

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

const appraisal_handlers = {
	refresh(frm) {
		if (!frm.doc.custom_pms_enabled) return;

		snapshot_ext_deadlines(frm);
		load_cycle_base_deadlines(frm);
		setTimeout(() => attach_ext_deadline_icons(frm), 150);

		frm.remove_custom_button(__("View Goals"));
		render_pms_banner(frm);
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

				if (stage === "Pending Review 1") {
					frm.add_custom_button(__("Submit Appraiser Review"), () => {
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

				if (stage === "Pending Review 2") {
					frm.add_custom_button(__("Submit Reviewer Review (Finalize)"), () => {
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

					frm.add_custom_button(__("Send Back to Appraiser"), () => {
						frappe.prompt(
							{
								label: __("Remarks for Appraiser"),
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
};

PMS_EXT_DEADLINE_FIELDS.forEach(([fname]) => {
	appraisal_handlers[fname] = function (frm) {
		cascade_ext_deadline(frm, fname);
	};
});

frappe.ui.form.on("Appraisal", appraisal_handlers);

frappe.ui.form.on("PMS KPI Row", {
	weightage(frm) {
		render_pms_banner(frm);
	},
	custom_pms_kpis_remove(frm) {
		render_pms_banner(frm);
	},
});
