function render_draft_banner(frm) {
	const rows = frm.doc.custom_pms_kpis || [];
	let total = 0;
	rows.forEach((r) => {
		total += flt(r.weightage);
	});
	total = flt(total, 2);
	const totalColor = total === 100 ? "green" : "orange";

	const html = `
		<div style="padding:10px 14px;border-radius:6px;background:var(--fg-color);border:1px solid var(--border-color);margin-bottom:10px;">
			<div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;">
				<div>
					<b>Next-Cycle Goal Draft</b> — Perspectives (Financial, Customer, Process, Team and Growth) are section titles only.
				</div>
				<div>
					<b>Total Weightage:</b>
					<span style="color:${totalColor};font-weight:700;">${total}% / 100%</span>
				</div>
			</div>
		</div>
	`;
	frm.fields_dict.pms_banner_html && frm.fields_dict.pms_banner_html.$wrapper.html(html);
}

frappe.ui.form.on("PMS Goal Draft", {
	refresh(frm) {
		render_draft_banner(frm);
		if (!frm.is_new()) {
			frm.add_custom_button(__("Copy from Previous Appraisal"), () => {
				frappe.confirm(
					__("Copy KRAs, KPIs, Targets, and Weightages from your previous Appraisal into this draft?"),
					() => {
						frm.call({
							method: "copy_from_previous_appraisal",
							doc: frm.doc,
							freeze: true,
							callback() {
								frm.reload_doc();
							},
						});
					}
				);
			});
		}
	},
});

frappe.ui.form.on("PMS KPI Row", {
	weightage(frm) {
		render_draft_banner(frm);
	},
	custom_pms_kpis_remove(frm) {
		render_draft_banner(frm);
	},
});
