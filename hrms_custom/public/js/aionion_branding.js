// Aionion HR Branding: Sanitize browser tab title & Desk icon labels, and dynamically hide blocked modules
(function () {
	function cleanTitle() {
		if (document.title && /frappe/i.test(document.title)) {
			document.title = document.title
				.replace(/-\s*Frappe\s*(HR)?/gi, "- Aionion HR")
				.replace(/\bFrappe\s*(HR)?\b/gi, "Aionion HR");
		}
	}

	function cleanDeskLabels() {
		const selectors = [
			".desktop-icon-label",
			".icon-title",
			".folder-title",
			".app-title",
			".case-label",
		];
		document.querySelectorAll(selectors.join(",")).forEach((el) => {
			if (el.textContent && el.textContent.trim() === "Frappe HR") {
				el.textContent = "Aionion HR";
			}
		});
	}

	function hideBlockedDeskIcons() {
		if (!window.frappe || !frappe.user_roles || frappe.user_roles.includes("System Manager")) {
			return;
		}
		const blocked = (frappe.boot && frappe.boot.user && frappe.boot.user.block_modules) || [];
		if (!blocked.length) return;

		const blockedSet = new Set(blocked.map((m) => m.toLowerCase()));
		// Map Desk Icon labels to their Module Def names when they differ
		const labelToModule = {
			"accounting": "accounts",
			"quality": "quality management",
			"frappe learning": "learning management software",
			"learning": "learning management software",
			"frappe crm": "crm",
			"erpnext settings": "setup",
			"framework": "core",
			"organization": "setup",
			"aionion insurance": "aionion custom",
		};

		document.querySelectorAll("a.desktop-icon, .desktop-icon").forEach((el) => {
			const labelEl = el.querySelector(".icon-title, .desktop-icon-label, .case-label");
			const rawLabel = (
				el.getAttribute("data-id") ||
				el.getAttribute("data-icon-name") ||
				el.getAttribute("data-name") ||
				(labelEl ? labelEl.textContent : "") ||
				""
			).trim();
			if (!rawLabel) return;

			const key = rawLabel.toLowerCase();
			const mappedModule = labelToModule[key] || key;
			if (blockedSet.has(key) || blockedSet.has(mappedModule)) {
				el.style.setProperty("display", "none", "important");
			}
		});
	}

	function applyBranding() {
		cleanTitle();
		cleanDeskLabels();
		hideBlockedDeskIcons();
	}

	applyBranding();
	setTimeout(applyBranding, 500);
	setTimeout(applyBranding, 1500);
	if (window.jQuery) {
		jQuery(document).on("page-change", applyBranding);
	}

	const titleElem = document.querySelector("title");
	if (titleElem) {
		new MutationObserver(cleanTitle).observe(titleElem, {
			subtree: true,
			characterData: true,
			childList: true,
		});
	}

	if (document.body) {
		new MutationObserver(() => {
			cleanDeskLabels();
			hideBlockedDeskIcons();
		}).observe(document.body, {
			subtree: true,
			childList: true,
		});
	}
})();
