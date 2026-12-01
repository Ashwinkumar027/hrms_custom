// Aionion HR Branding: Sanitize browser tab title & Desk icon labels from "Frappe HR" -> "Aionion HR"
(function () {
	function cleanTitle() {
		if (document.title && /frappe/i.test(document.title)) {
			document.title = document.title
				.replace(/-\s*Frappe\s*(HR)?/gi, "- Aionion HR")
				.replace(/\bFrappe\s*(HR)?\b/gi, "Aionion HR");
		}
	}

	function cleanDeskLabels() {
		// Replace "Frappe HR" text in Desk icon labels and folder popup titles without changing DB keys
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

	function applyBranding() {
		cleanTitle();
		cleanDeskLabels();
	}

	applyBranding();

	const titleElem = document.querySelector("title");
	if (titleElem) {
		new MutationObserver(cleanTitle).observe(titleElem, {
			subtree: true,
			characterData: true,
			childList: true,
		});
	}

	if (document.body) {
		new MutationObserver(cleanDeskLabels).observe(document.body, {
			subtree: true,
			childList: true,
		});
	}
})();
