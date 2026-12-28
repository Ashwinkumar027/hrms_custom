const DEFAULT_PMS_GRADE_SCALE = [
	{ grade: "A", min_score: 4.5, max_score: 5.0, description: "Outstanding" },
	{ grade: "B", min_score: 3.5, max_score: 4.49, description: "Exceeds Expectations" },
	{ grade: "C", min_score: 2.5, max_score: 3.49, description: "Meets Expectations" },
	{ grade: "D", min_score: 1.5, max_score: 2.49, description: "Needs Improvement" },
	{ grade: "E", min_score: 0.0, max_score: 1.49, description: "Unsatisfactory" },
];

const PMS_CYCLE_DEADLINE_FIELDS = [
	"custom_goal_setting_deadline",
	"custom_goal_approval_deadline",
	"custom_self_rating_deadline",
	"custom_review_1_deadline",
	"custom_review_2_deadline",
	"custom_final_report_edit_deadline",
	"custom_final_results_email_date",
];

const PMS_CALENDAR_ICON_SVG = `
	<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:block;">
		<rect x="3" y="4" width="18" height="18" rx="2" ry="2"></rect>
		<line x1="16" y1="2" x2="16" y2="6"></line>
		<line x1="8" y1="2" x2="8" y2="6"></line>
		<line x1="3" y1="10" x2="21" y2="10"></line>
	</svg>`;

function get_cycle_period_options(freq) {
	if (freq === "Quarterly (4/Year)") {
		return "\nQ1 (Apr - Jun)\nQ2 (Jul - Sep)\nQ3 (Oct - Dec)\nQ4 (Jan - Mar)";
	}
	if (freq === "Half-Yearly (2/Year)") {
		return "\nH1 (Apr - Sep)\nH2 (Oct - Mar)";
	}
	if (freq === "Annual (1/Year)") {
		return "\nFY (Apr - Mar)";
	}
	return "\nQ1 (Apr - Jun)\nQ2 (Jul - Sep)\nQ3 (Oct - Dec)\nQ4 (Jan - Mar)\nH1 (Apr - Sep)\nH2 (Oct - Mar)\nFY (Apr - Mar)";
}

function get_indian_fy_range(period) {
	if (!period) return null;
	const code = String(period).trim().split(" ")[0].toUpperCase();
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
	return ranges[code] || null;
}

function sync_cycle_period_options(frm) {
	const freq = frm.doc.custom_cycle_frequency;
	frm.set_df_property("custom_cycle_period", "options", get_cycle_period_options(freq));
	frm.refresh_field("custom_cycle_period");
}

function snapshot_cycle_deadlines(frm) {
	frm._pms_prev_deadlines = {};
	PMS_CYCLE_DEADLINE_FIELDS.forEach((f) => {
		frm._pms_prev_deadlines[f] = frm.doc[f] || "";
	});
}

function cascade_cycle_deadline(frm, changed_field) {
	if (frm._shifting_deadlines) return;
	if (!frm._pms_prev_deadlines) snapshot_cycle_deadlines(frm);

	const old_val = frm._pms_prev_deadlines[changed_field];
	const new_val = frm.doc[changed_field];
	frm._pms_prev_deadlines[changed_field] = new_val || "";

	if (!old_val || !new_val) return;
	const delta = frappe.datetime.get_diff(new_val, old_val);
	if (delta <= 0) return;

	const idx = PMS_CYCLE_DEADLINE_FIELDS.indexOf(changed_field);
	if (idx < 0) return;

	frm._shifting_deadlines = true;
	const updates = {};
	let shifted = 0;
	for (let i = idx + 1; i < PMS_CYCLE_DEADLINE_FIELDS.length; i++) {
		const f = PMS_CYCLE_DEADLINE_FIELDS[i];
		const cur = frm.doc[f];
		if (!cur) continue;
		const next_date = frappe.datetime.add_days(cur, delta);
		updates[f] = next_date;
		frm._pms_prev_deadlines[f] = next_date;
		shifted++;
	}

	const done = () => {
		frm._shifting_deadlines = false;
		if (shifted > 0) {
			frappe.show_alert({
				message: __("Shifted {0} following deadline(s) forward by +{1} day(s).", [shifted, delta]),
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

function attach_deadline_calendar_icons(frm, fields) {
	fields.forEach((fname) => {
		const field = frm.fields_dict && frm.fields_dict[fname];
		if (!field || !field.$wrapper) return;
		const $input = field.$wrapper.find("input");
		if (!$input.length) return;
		const $parent = $input.parent();
		if ($parent.find(".pms-cal-icon").length) return;
		$parent.css("position", "relative");
		$input.css("padding-right", "30px");
		const $icon = $(
			`<span class="pms-cal-icon" title="${__("Pick date")}" style="position:absolute;right:8px;top:50%;transform:translateY(-50%);color:#64748b;cursor:pointer;display:flex;align-items:center;z-index:2;">${PMS_CALENDAR_ICON_SVG}</span>`
		);
		$icon.on("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			$input.trigger("focus").trigger("click");
		});
		$parent.append($icon);
	});
}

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
		{ label: __("Appraiser & Reviewer"), val: s.pending_reviews, bg: "#faf5ff", color: "#7e22ce", border: "#e9d5ff" },
		{ label: __("Calibration"), val: s.final_calibration, bg: "#fdf4ff", color: "#a21caf", border: "#f5d0fe" },
		{ label: __("Completed"), val: s.completed, bg: "#f0fdf4", color: "#15803d", border: "#bbf7d0" },
	];

	const html = `
		<div class="pms-cycle-summary-grid" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:10px;width:100%;padding:8px 0 12px;">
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

	frm.dashboard.wrapper.find(".pms-cycle-summary-grid").remove();
	frm.dashboard.wrapper.prepend(html);
}

const cycle_handlers = {
	onload(frm) {
		ensure_default_grade_scale(frm);
		snapshot_cycle_deadlines(frm);
	},

	custom_pms_enabled(frm) {
		ensure_default_grade_scale(frm);
		if (frm.doc.custom_pms_enabled) {
			sync_cycle_period_options(frm);
			attach_deadline_calendar_icons(frm, PMS_CYCLE_DEADLINE_FIELDS);
		}
	},

	refresh(frm) {
		if (!frm.doc.custom_pms_enabled) return;

		sync_cycle_period_options(frm);
		snapshot_cycle_deadlines(frm);
		setTimeout(() => attach_deadline_calendar_icons(frm, PMS_CYCLE_DEADLINE_FIELDS), 150);

		frm.remove_custom_button(__("View Goals"));

		if (!frm.is_new() && frm.doc.status === "In Progress" && frm.doc.__onload && frm.doc.__onload.appraisals_created) {
			frm.remove_custom_button(__("Create Appraisals"));
		}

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

					const appraiseeCount = (frm.doc.appraisees || []).length;
					if (frm.doc.status === "In Progress" && s.total > 0 && s.total >= appraiseeCount) {
						frm.remove_custom_button(__("Create Appraisals"));
					}
				},
			});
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

		ensure_default_grade_scale(frm);

		if (frappe.user.has_role("HR Manager") || frappe.user.has_role("System Manager")) {
			frm.add_custom_button(__("Load Company Employees & Appraisers"), () => {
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
				freeze_message: __("Loading Company Employees & Appraisers..."),
				callback() {
					frm.refresh_field("appraisees");
				},
			});
		}
	},

	create_appraisals(frm) {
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
		sync_cycle_period_options(frm);
		if (frm.doc.custom_cycle_frequency === "Annual (1/Year)") {
			frm.set_value("custom_cycle_period", "FY (Apr - Mar)");
			frm.trigger("custom_cycle_period");
		}
	},

	custom_cycle_period(frm) {
		const range = get_indian_fy_range(frm.doc.custom_cycle_period);
		if (range) {
			frm.set_value("start_date", range[0]);
			frm.set_value("end_date", range[1]);
		}
	},
};

PMS_CYCLE_DEADLINE_FIELDS.forEach((fname) => {
	cycle_handlers[fname] = function (frm) {
		cascade_cycle_deadline(frm, fname);
	};
});

frappe.ui.form.on("Appraisal Cycle", cycle_handlers);
