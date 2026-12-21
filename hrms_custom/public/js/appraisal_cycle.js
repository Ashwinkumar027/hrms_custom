const DEFAULT_PMS_GRADE_SCALE = [
	{ grade: "A", min_score: 4.5, max_score: 5.0, description: "Outstanding" },
	{ grade: "B", min_score: 3.5, max_score: 4.49, description: "Exceeds Expectations" },
	{ grade: "C", min_score: 2.5, max_score: 3.49, description: "Meets Expectations" },
	{ grade: "D", min_score: 1.5, max_score: 2.49, description: "Needs Improvement" },
	{ grade: "E", min_score: 0.0, max_score: 1.49, description: "Unsatisfactory" },
];

function ensure_default_grade_scale(frm) {
	if (!frm.doc.custom_pms_enabled || !frm.is_new()) return;
	if (frm.doc.custom_grade_scale && frm.doc.custom_grade_scale.length) return;
	DEFAULT_PMS_GRADE_SCALE.forEach((row) => {
		const child = frm.add_child("custom_grade_scale");
		child.grade = row.grade;
		child.min_score = row.min_score;
		child.max_score = row.max_score;
		child.description = row.description;
	});
	frm.refresh_field("custom_grade_scale");
	if (frm.fields_dict.custom_grade_scale && frm.fields_dict.custom_grade_scale.grid) {
		frm.fields_dict.custom_grade_scale.grid.refresh();
	}
}

function render_pms_cycle_dashboard(frm, s) {
	if (!frm.dashboard) return;
	// Hide legacy Frappe Stats section completely so there are zero duplicates or blank bars
	if (frm.dashboard.stats_area_row) {
		frm.dashboard.stats_area_row.empty();
	}
	if (frm.dashboard.stats_area) {
		frm.dashboard.stats_area.hide();
	}
	frm.dashboard.show();

	const cards = [
		{ label: __("Total"), val: s.total, bg: "#eff6ff", color: "#1d4ed8", border: "#bfdbfe" },
		{ label: __("Goals"), val: s.goal_setting, bg: "#fff7ed", color: "#c2410c", border: "#fed7aa" },
		{ label: __("Goal Approval"), val: s.pending_approval, bg: "#fffbeb", color: "#b45309", border: "#fde68a" },
		{ label: __("Self-Rating"), val: s.self_rating, bg: "#f0f9ff", color: "#0369a1", border: "#bae6fd" },
		{ label: __("Reviews (1 & 2)"), val: s.pending_reviews, bg: "#faf5ff", color: "#7e22ce", border: "#e9d5ff" },
		{ label: __("Calibration"), val: s.final_calibration, bg: "#fdf4ff", color: "#a21caf", border: "#f5d0fe" },
		{ label: __("Completed"), val: s.completed, bg: "#f0fdf4", color: "#15803d", border: "#bbf7d0" },
	];

	const html = `
		<div class="pms-cycle-summary-grid" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(115px,1fr));gap:10px;width:100%;padding:8px 0 12px;">
			${cards
				.map(
					(c) => `
				<div style="background:${c.bg};border:1px solid ${c.border};border-radius:10px;padding:10px 8px;text-align:center;">
					<div style="font-size:20px;font-weight:700;color:${c.color};line-height:1.1;">${c.val}</div>
					<div style="font-size:10.5px;font-weight:600;color:#475569;margin-top:4px;text-transform:uppercase;letter-spacing:0.03em;">${c.label}</div>
				</div>`
				)
				.join("")}
		</div>`;

	// Mount directly at top of dashboard wrapper (never collapsed or overwritten by core Stats)
	frm.dashboard.wrapper.find(".pms-cycle-summary-grid").remove();
	frm.dashboard.wrapper.prepend(html);
}

frappe.ui.form.on("Appraisal Cycle", {
	onload(frm) {
		ensure_default_grade_scale(frm);
	},

	custom_pms_enabled(frm) {
		ensure_default_grade_scale(frm);
	},

	refresh(frm) {
		if (!frm.doc.custom_pms_enabled) return;

		// Hide legacy HRMS View Goals button
		frm.remove_custom_button(__("View Goals"));

		// Hide Create Appraisals immediately when cycle is In Progress and appraisals already exist
		if (!frm.is_new() && frm.doc.status === "In Progress" && frm.doc.__onload && frm.doc.__onload.appraisals_created) {
			frm.remove_custom_button(__("Create Appraisals"));
		}

		// Cleanly replace core HRMS dashboard stats (prevents duplicates & legacy noise)
		if (!frm.is_new()) {
			frm.dashboard.clear_headline();
			if (frm.dashboard.stats_area_row) {
				frm.dashboard.stats_area_row.empty();
			}
			frm.call({
				method: "get_pms_cycle_summary",
				doc: frm.doc,
				callback(r) {
					if (!r.message) return;
					const s = r.message;
					render_pms_cycle_dashboard(frm, s);

					// Double-check Create Appraisals hidden once all appraisees are launched
					const appraiseeCount = (frm.doc.appraisees || []).length;
					if (frm.doc.status === "In Progress" && s.total > 0 && s.total >= appraiseeCount) {
						frm.remove_custom_button(__("Create Appraisals"));
					}
				},
			});
			// Hide legacy Stats section & unused Goal / Employee Performance Feedback dashboard links
			setTimeout(() => {
				if (frm.dashboard.stats_area) {
					frm.dashboard.stats_area.hide();
				}
				if (frm.dashboard.links_area) {
					frm.dashboard.links_area.find(".document-link").each(function () {
						const dt = $(this).attr("data-doctype") || "";
						const txt = $(this).text() || "";
						if (
							dt === "Goal" ||
							dt === "Employee Performance Feedback" ||
							txt.includes("Employee Performance Feedback") ||
							txt.trim() === "Goal"
						) {
							$(this).hide();
						}
					});
				}
			}, 250);
		}

		// Pre-populate default A-E grade scale on new cycles
		ensure_default_grade_scale(frm);

		if (frappe.user.has_role("HR Manager") || frappe.user.has_role("System Manager")) {
			frm.add_custom_button(__("Load Company Employees & Reviewers"), () => {
				if (!frm.doc.company) {
					frappe.msgprint(__("Please select a Company first."));
					return;
				}
				frm.call({
					method: "set_employees",
					doc: frm.doc,
					freeze: true,
					freeze_message: __("Loading Company Employees & Reporting Chain..."),
					callback() {
						frm.refresh_field("appraisees");
						frm.dirty();
					},
				});
			}, __("PMS Actions"));
		}

		// HR Admin action to dispatch Final Performance Results immediately (only while cycle is In Progress)
		if (
			!frm.is_new() &&
			frm.doc.status === "In Progress" &&
			(frappe.user.has_role("HR Manager") || frappe.user.has_role("System Manager"))
		) {
			frm.add_custom_button(__("Send Final Results Now"), () => {
				const editDeadline = frm.doc.custom_final_report_edit_deadline;
				const isBeforeEditDeadline = editDeadline && frappe.datetime.get_today() <= editDeadline;
				const confirmMsg = isBeforeEditDeadline
					? __(
							"Warning: The Final Report Editing deadline ({0}) has not passed yet. Leadership may still be calibrating scores. Are you sure you want to send Final Performance Results emails now?",
							[editDeadline]
						)
					: __("Send Final Performance Results emails to all completed/calibrated employees in this cycle?");

				frappe.confirm(confirmMsg, () => {
					frm.call({
						method: "send_final_results_now",
						doc: frm.doc,
						freeze: true,
						freeze_message: __("Dispatching Final Results..."),
						callback(r) {
							if (r.message) {
								frappe.msgprint(
									__("Final Performance Results emailed to {0} employee(s).", [
										r.message.sent_count || 0,
									])
								);
								frm.reload_doc();
							}
						},
					});
				});
			}, __("PMS Actions"));
		}
	},

	company(frm) {
		if (frm.doc.custom_pms_enabled && frm.doc.company && frm.is_new()) {
			frm.call({
				method: "set_employees",
				doc: frm.doc,
				freeze: true,
				freeze_message: __("Loading Company Employees & Reviewers..."),
				callback() {
					frm.refresh_field("appraisees");
				},
			});
		}
	},

	create_appraisals(frm) {
		// Ensure any inline HR edits to 1st/2nd Reviewer or Leadership are saved before launching
		const savePromise = frm.is_dirty() ? frm.save() : Promise.resolve();
		savePromise.then(() => {
			frm.call({
				method: "create_appraisals",
				doc: frm.doc,
				freeze: true,
			}).then((r) => {
				if (!r.exc) {
					frm.reload_doc();
				}
			});
		});
	},

	custom_cycle_frequency(frm) {
		const freq = frm.doc.custom_cycle_frequency;
		if (freq === "Quarterly (4/Year)") {
			frm.set_df_property("custom_cycle_period", "options", "\nQ1\nQ2\nQ3\nQ4");
		} else if (freq === "Half-Yearly (2/Year)") {
			frm.set_df_property("custom_cycle_period", "options", "\nH1\nH2");
		} else if (freq === "Annual (1/Year)") {
			frm.set_df_property("custom_cycle_period", "options", "\nFY");
			frm.set_value("custom_cycle_period", "FY");
			frm.trigger("custom_cycle_period");
		}
		frm.refresh_field("custom_cycle_period");
	},

	custom_cycle_period(frm) {
		const period = frm.doc.custom_cycle_period;
		if (!period) return;
		const todayObj = frappe.datetime.str_to_obj(frappe.datetime.get_today());
		const year = todayObj.getFullYear();
		const month = todayObj.getMonth() + 1;
		// Indian FY starts April 1: Jan-Mar belongs to the FY that started the previous calendar year
		const fy = month < 4 ? year - 1 : year;
		const ranges = {
			Q1: [`${fy}-04-01`, `${fy}-06-30`],
			Q2: [`${fy}-07-01`, `${fy}-09-30`],
			Q3: [`${fy}-10-01`, `${fy}-12-31`],
			Q4: [`${fy + 1}-01-01`, `${fy + 1}-03-31`],
			H1: [`${fy}-04-01`, `${fy}-09-30`],
			H2: [`${fy}-10-01`, `${fy + 1}-03-31`],
			FY: [`${fy}-04-01`, `${fy + 1}-03-31`],
		};
		if (ranges[period]) {
			frm.set_value("start_date", ranges[period][0]);
			frm.set_value("end_date", ranges[period][1]);
		}
	},
});
