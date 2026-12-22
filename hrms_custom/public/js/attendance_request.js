frappe.ui.form.on("Attendance Request", {
	onload(frm) {
		frm.ignore_doctypes_on_cancel_all = ["Attendance"];
	},
	refresh(frm) {
		frm.ignore_doctypes_on_cancel_all = ["Attendance"];
		render_checkin_punches(frm);
	},
	employee(frm) {
		render_checkin_punches(frm);
	},
	from_date(frm) {
		render_checkin_punches(frm);
	},
	to_date(frm) {
		render_checkin_punches(frm);
	},
});

function build_half_day_warning_html(frm) {
	if (!frm.doc.half_day) {
		return "";
	}
	return (
		`<div style="margin-bottom:6px;padding:6px 10px;border-radius:4px;background:#fff7ed;border:1px solid #fdba74;color:#9a3412;">` +
		`<b>${__("Half Day Request")}:</b> ` +
		`${__("Hours covered (including valid real punches; auto-closed checkouts are excluded) are below the shift full-day threshold.")}` +
		`</div>`
	);
}

function render_checkin_punches(frm) {
	if (!frm.doc.employee || !frm.doc.from_date) {
		frm.dashboard.clear_headline();
		if (frm.doc.half_day) {
			frm.dashboard.set_headline(build_half_day_warning_html(frm), "orange");
		}
		return;
	}
	frappe.call({
		method: "hrms_custom.overrides.attendance_request.get_attendance_request_checkins",
		args: {
			employee: frm.doc.employee,
			from_date: frm.doc.from_date,
			to_date: frm.doc.to_date || frm.doc.from_date,
		},
		callback(r) {
			const punches = r.message || [];
			const half_day_html = build_half_day_warning_html(frm);
			frm.dashboard.clear_headline();
			if (!punches.length) {
				frm.dashboard.set_headline(
					half_day_html +
						__("No Employee Checkin punches recorded for {0}.", [frm.doc.from_date]),
					"orange"
				);
				return;
			}
			const rows_html = punches
				.map((p) => {
					const time_part = (p.time || "").split(" ")[1] || p.time;
					const badge = p.custom_auto_closed
						? ' <span class="badge badge-warning">Auto-closed</span>'
						: "";
					return `<tr><td><b>${frappe.utils.escape_html(p.log_type || "")}</b></td><td>${frappe.utils.escape_html(time_part)}${badge}</td></tr>`;
				})
				.join("");
			frm.dashboard.set_headline(
				half_day_html +
					`<div><b>${__("Recorded Punches")} (${frappe.utils.escape_html(frm.doc.from_date)}):</b>` +
					`<table class="table table-condensed table-bordered" style="margin-top:6px;margin-bottom:0;max-width:360px;">` +
					`<thead><tr><th>${__("Type")}</th><th>${__("Time")}</th></tr></thead>` +
					`<tbody>${rows_html}</tbody></table></div>`,
				frm.doc.half_day ? "orange" : "blue"
			);
		},
	});
}
