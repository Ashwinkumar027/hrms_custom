import re
import frappe
from hrms.www.hrms import get_context as stock_get_context

no_cache = 1

HIDE_CSS = """
<style>
a[href^="/hrms/shift-requests"],
a[href^="/hrms/employee-advances"],
a[href^="/hrms/expense-claims"],
[data-hide-shift-section="true"] { display: none !important; }

ion-tab-button[tab="Expenses"],
ion-tab-button[href*="expense-claims"],
#tab-button-Expenses { display: none !important; }

@media (min-width: 640px) {
    .sm\\:w-96 {
        margin-left: auto !important;
        margin-right: auto !important;
    }
}

/* Mobile PWA Canvas & Color Polish: uniform cool slate canvas so white cards pop with zero colorless dead gaps */
html, body, #app, ion-app, ion-router-outlet, .ion-page, ion-content {
    --background: #f1f5f9 !important;
    background-color: #f1f5f9 !important;
}

ion-content .bg-gray-50,
ion-content .bg-gray-100 {
    background-color: #f1f5f9 !important;
}

ion-header, ion-toolbar, ion-tab-bar {
    --background: #ffffff !important;
    background-color: #ffffff !important;
    border-color: #e2e8f0 !important;
}

ion-content .bg-white.rounded,
ion-content .bg-white.rounded-lg,
ion-content .bg-white.rounded-md,
ion-content .bg-white.shadow,
ion-content .bg-white.shadow-sm {
    border: 1px solid #e2e8f0 !important;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04) !important;
}

/* Tighten oversized dead vertical gaps between PWA sections */
ion-content .gap-8,
ion-content .gap-10 {
    gap: 16px !important;
}
ion-content .py-6,
ion-content .py-8 {
    padding-top: 14px !important;
    padding-bottom: 14px !important;
}

/* Mobile PWA Polish: hidden coarse-pointer scrollbars, dialogs, shimmer, micro-interactions, salary blur */
@media (pointer: coarse) {
    ::-webkit-scrollbar { display: none; width: 0; height: 0; }
    * { scrollbar-width: none; }
}

ion-modal::part(content) {
    border-radius: 18px 18px 0 0;
}

ion-modal .rounded.border-4.overflow-hidden {
    width: 100% !important;
    height: 200px !important;
}

ion-modal iframe {
    width: 100% !important;
    min-width: 100% !important;
    height: 200px !important;
    border: 0 !important;
    display: block !important;
}

.toaster, [data-sonner-toaster] {
    bottom: 76px !important;
}

.aion-ql-icon {
    width: 32px;
    height: 32px;
    border-radius: 9px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}
.aion-ql-blue { background: #eff6ff; color: #2563eb; }
.aion-ql-emerald { background: #ecfdf5; color: #059669; }
.aion-ql-indigo { background: #eef2ff; color: #4f46e5; }
.aion-ql-amber { background: #fffbeb; color: #d97706; }
.aion-ql-slate { background: #f1f5f9; color: #475569; }

.aion-select {
    appearance: none;
    -webkit-appearance: none;
    padding-right: 28px !important;
    background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='%2364748b' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpolyline points='6 9 12 15 18 9'/%3E%3C/svg%3E");
    background-repeat: no-repeat;
    background-position: right 8px center;
    background-size: 14px 14px;
}

.aion-tap { transition: transform 0.12s ease; }
.aion-tap:active { transform: scale(0.985); }

.aion-salary-blur {
    filter: blur(5px) !important;
    user-select: none !important;
    -webkit-user-select: none !important;
}

dialog.aion-dialog,
dialog.aion-dialog:focus,
dialog.aion-dialog:focus-visible {
    outline: none !important;
}

dialog.aion-dialog::backdrop {
    background: rgba(15, 23, 42, 0.45);
}

dialog.aion-dialog[open] {
    overscroll-behavior: contain;
    animation: aion-sheet-up 0.2s cubic-bezier(0.22, 1, 0.36, 1);
}

.aion-skeleton {
    background: linear-gradient(90deg, #f1f5f9 25%, #e2e8f0 50%, #f1f5f9 75%);
    background-size: 200% 100%;
    animation: aion-shimmer 1.2s infinite;
}

.aion-spin {
    animation: aion-rotate 0.8s linear infinite;
}

.aion-live-dot {
    animation: aion-pulse 1.8s ease-in-out infinite;
}

@keyframes aion-sheet-up {
    from { opacity: 0; transform: translateY(14px); }
    to { opacity: 1; transform: translateY(0); }
}

@keyframes aion-shimmer {
    0% { background-position: 200% 0; }
    100% { background-position: -200% 0; }
}

@keyframes aion-rotate {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
}

@keyframes aion-pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.4; }
}

@media (prefers-reduced-motion: reduce) {
    dialog.aion-dialog[open], .aion-skeleton, .aion-spin, .aion-live-dot, .aion-tap {
        animation: none !important;
        transition: none !important;
    }
}
</style>
"""

# JINJA WARNING: GATE_JS is spliced into the stock HTML and the whole page
# is then passed through frappe.render_template() (Jinja). No two closing
# braces are currently adjacent, so nothing here parses as a Jinja
# expression — but any future edit that produces "}}" (e.g. reformatting
# nested blocks) will be interpreted by Jinja and can break the page.
# Watch for that when editing this block.
#
# FRAGILITY: this gates on stock HRMS UI text ("Latitude" in the coordinate
# span, "Unable to retrieve your location" for the geolocation-error state,
# "Confirm Check" in the button label). If a future hrms/Frappe HR upgrade
# changes any of that wording or adds translations, the corresponding match
# silently stops firing. For "Latitude" or "Confirm Check" this fails closed
# (safe) — the confirm button stays disabled forever. For the error string,
# it degrades rather than breaks: the error branch just never fires and the
# button falls through to the generic "Fetching your location…" state
# instead of the more specific enable-location message. Re-check this block
# after any hrms app upgrade.
GATE_JS = """
<script>
(function () {
	var ORIGINAL_LABEL_ATTR = "data-gate-original-label";
	var FETCHING_LABEL = "Fetching your location\\u2026";
	var pending = null;

	function findCoordSpans() {
		return document.querySelectorAll("span.font-medium.text-gray-500.text-sm");
	}

	function findConfirmButtons() {
		// Match on label text OR on our own tag: once applyGate() overwrites
		// the label node with FETCHING_LABEL, "Confirm Check" no longer
		// appears anywhere under the button, so the tag is what keeps a
		// gated button findable on the next pass (otherwise it can never be
		// re-enabled once coordinates resolve).
		var buttons = document.querySelectorAll("button");
		var matches = [];
		for (var i = 0; i < buttons.length; i++) {
			var btn = buttons[i];
			var hasConfirmLabel = btn.textContent && btn.textContent.indexOf("Confirm Check") !== -1;
			if (hasConfirmLabel || btn.hasAttribute(ORIGINAL_LABEL_ATTR)) {
				matches.push(btn);
			}
		}
		return matches;
	}

	// Vue owns the button's child vnodes. Writing btn.textContent replaces
	// that whole subtree with a bare text node, which fights Vue's own
	// re-renders. Instead descend to the innermost element that actually
	// carries the label text (skipping empty icon-only siblings) and write
	// only there.
	function findLabelNode(el) {
		var textChildren = [];
		for (var i = 0; i < el.children.length; i++) {
			var child = el.children[i];
			if (child.textContent && child.textContent.trim().length > 0) {
				textChildren.push(child);
			}
		}
		if (textChildren.length === 1) {
			return findLabelNode(textChildren[0]);
		}
		return el;
	}

	// Three states share the same span (span.font-medium.text-gray-500.text-sm),
	// distinguished only by text. "resolved" takes priority over "error" in
	// case both substrings somehow co-occur; anything unrecognised (including
	// the literal "Locating...") falls into "locating".
	function findGeoState() {
		var spans = findCoordSpans();
		if (!spans || spans.length === 0) {
			return "no_geo";
		}
		for (var i = 0; i < spans.length; i++) {
			var text = spans[i].textContent || "";
			if (text.indexOf("Latitude") !== -1) {
				return "resolved";
			}
		}
		for (var i = 0; i < spans.length; i++) {
			var text = spans[i].textContent || "";
			if (text.indexOf("Unable to retrieve your location") !== -1) {
				return "error";
			}
		}
		return "locating";
	}

	function errorLabelFor(original) {
		if (original.indexOf("Check In") !== -1) {
			return "Enable location to check in";
		}
		if (original.indexOf("Check Out") !== -1) {
			return "Enable location to check out";
		}
		return "Enable location access";
	}

	function applyGate() {
		var state = findGeoState();

		var buttons = findConfirmButtons();
		for (var j = 0; j < buttons.length; j++) {
			var btn = buttons[j];
			if (
				btn.hasAttribute("data-gate-submitting") ||
				btn.getAttribute("aria-busy") === "true" ||
				btn.querySelector("svg.animate-spin, .animate-spin")
			) {
				continue;
			}
			var labelNode = findLabelNode(btn);

			// findLabelNode() falls back to the button itself when it can't
			// find a single text-bearing child element (label not yet
			// rendered, or a bare text node). Writing to the button in that
			// case is exactly the subtree-destroying write we're avoiding —
			// skip until the label has its own node to write into.
			if (labelNode === btn) {
				continue;
			}

			var seen = labelNode.textContent || "";
			if (seen.indexOf("Confirm Check") !== -1) {
				if (btn.getAttribute(ORIGINAL_LABEL_ATTR) !== seen) {
					btn.setAttribute(ORIGINAL_LABEL_ATTR, seen);
				}
			} else if (!btn.hasAttribute(ORIGINAL_LABEL_ATTR)) {
				continue;
			}
			var original = btn.getAttribute(ORIGINAL_LABEL_ATTR);

			if (state === "no_geo") {
				if (labelNode.textContent !== original) labelNode.textContent = original;
			} else if (state === "resolved") {
				if (btn.disabled) btn.disabled = false;
				if (labelNode.textContent !== original) labelNode.textContent = original;
			} else if (state === "error") {
				if (!btn.disabled) btn.disabled = true;
				var errorLabel = errorLabelFor(original);
				if (labelNode.textContent !== errorLabel) labelNode.textContent = errorLabel;
			} else {
				if (!btn.disabled) btn.disabled = true;
				if (labelNode.textContent !== FETCHING_LABEL) labelNode.textContent = FETCHING_LABEL;
			}
		}
	}

	function scheduleApply() {
		if (pending) return;
		pending = requestAnimationFrame(function () {
			pending = null;
			applyGate();
		});
	}

	var observer = new MutationObserver(scheduleApply);
	observer.observe(document.body, {
		subtree: true,
		childList: true,
		characterData: true
	});

	scheduleApply();
})();
</script>
"""


# The PWA's own onError() handlers discard the real server error and show a
# generic toast instead, even though the failing response carries the real
# message in `_server_messages` (frappe-ui itself parses this into
# `error.messages` internally, but the callbacks below don't accept the
# error argument, so it's read and then thrown away). We can't touch
# apps/hrms, so this patches around it from outside: wrap window.fetch to
# capture the real message from any failed request, then watch for a
# generic toast's text node and swap it in before it renders. Two
# components generate these generic toasts with different wording:
#   - FormView.vue (save/submit/cancel/delete on the detail form):
#     "Error creating/updating/deleting {doctype}"
#   - RequestActionSheet.vue (Approve/Reject/Submit/Cancel from the "My
#     Requests" action sheet, via getFailureMessage()): "Approval failed!",
#     "Rejection failed!", "Document submission failed!", "Document
#     cancellation failed!"
#
# FRAGILITY: matches toast text against the literal strings/prefixes each
# component currently generates. If a future hrms upgrade rewords either
# toast, matching for that one stops firing and the generic message is
# shown as before (fails closed, no breakage) — re-check after any hrms
# app upgrade, same as GATE_JS above.
#
# LIMITATION: the captured message is a single global "last error", keyed
# only by response failure + a short TTL, not by request. Concurrent
# in-flight requests (e.g. a failing save racing a parallel attachment
# upload) could in theory attribute the wrong message to a toast. Accepted
# as a low-probability edge case for a lightweight, non-invasive patch.
ERROR_TOAST_JS = """
<script>
(function () {
	var GENERIC_TOAST_PREFIX = /^Error (creating|updating|deleting|applying workflow action)/;
	var GENERIC_TOAST_EXACT = [
		"Approval failed!",
		"Rejection failed!",
		"Document submission failed!",
		"Document cancellation failed!",
	];
	var MESSAGE_TTL_MS = 5000;
	var lastServerMessage = null;
	var lastServerMessageAt = 0;

	function isGenericToast(text) {
		if (GENERIC_TOAST_PREFIX.test(text)) return true;
		return GENERIC_TOAST_EXACT.indexOf(text) !== -1;
	}

	// Textarea trick: assigning to .innerHTML on a <textarea> is parsed in
	// RCDATA mode, which decodes entities but never creates child elements
	// (no <img onerror>, no script execution) — a safe way to decode
	// entities in untrusted text without a real HTML-parsing sanitizer.
	function decodeEntities(str) {
		var textarea = document.createElement("textarea");
		textarea.innerHTML = str;
		return textarea.value;
	}

	function stripHtml(str) {
		var withoutTags = String(str).replace(/<[^>]*>/g, "");
		return decodeEntities(withoutTags).trim();
	}

	// Mirrors the parsing frappe-ui's own frappeRequest.js does for
	// error._server_messages (JSON array of JSON-encoded {message: ...}
	// objects), since we have no access to its internal parsed error here.
	function extractServerMessage(bodyText) {
		try {
			var data = JSON.parse(bodyText);
			if (!data._server_messages) return null;
			var raw = JSON.parse(data._server_messages);
			var messages = [];
			for (var i = 0; i < raw.length; i++) {
				try {
					var obj = JSON.parse(raw[i]);
					if (obj && obj.message) messages.push(stripHtml(obj.message));
				} catch (e) {}
			}
			return messages.length ? messages.join(" ") : null;
		} catch (e) {}
		try {
			var errData = JSON.parse(bodyText);
			if (errData && errData.exception) {
				var exc = String(errData.exception);
				var colonIdx = exc.indexOf(": ");
				return stripHtml(colonIdx !== -1 ? exc.slice(colonIdx + 2) : exc);
			}
		} catch (e2) {}
		return null;
	}

	var isRequestInFlight = false;
	window.addEventListener(
		"click",
		function (e) {
			var target = e.target && e.target.closest ? e.target.closest("button") : null;
			if (!target) return;
			var text = (target.textContent || "").trim();
			if (text === "Save" || text === "Submit" || text === "Approve" || text === "Reject" || text === "Cancel") {
				if (isRequestInFlight) {
					e.preventDefault();
					e.stopImmediatePropagation();
					return false;
				}
				isRequestInFlight = true;
				setTimeout(function () {
					isRequestInFlight = false;
				}, 1500);
			}
		},
		true
	);

	function getOpenIonModalTarget() {
		return (
			document.querySelector("ion-modal.show-modal .ion-page") ||
			document.querySelector("ion-modal.show-modal")
		);
	}

	function hasVisibleFrappeToast(msg) {
		if (getOpenIonModalTarget()) return false;
		var toastRoot = document.getElementById("frappeui-toast-root");
		if (!toastRoot) return false;
		var items = toastRoot.querySelectorAll(".pointer-events-auto");
		for (var i = 0; i < items.length; i++) {
			if ((items[i].textContent || "").indexOf(msg) !== -1) return true;
		}
		return false;
	}

	function showFallbackErrorToast(msg) {
		if (!msg) return;
		if (hasVisibleFrappeToast(msg)) return;
		var modalTarget = getOpenIonModalTarget();
		var container = null;
		if (modalTarget) {
			container = modalTarget.querySelector(".hrms-custom-modal-error-root");
			if (!container) {
				container = document.createElement("div");
				container.className = "hrms-custom-modal-error-root";
				container.style.cssText = "position:absolute;top:24px;left:16px;right:16px;z-index:999999;pointer-events:none;display:flex;flex-direction:column;gap:8px;";
				modalTarget.insertBefore(container, modalTarget.firstChild);
			}
		} else {
			container = document.getElementById("hrms-custom-error-toast-root");
			if (!container) {
				container = document.createElement("div");
				container.id = "hrms-custom-error-toast-root";
				container.style.cssText = "position:fixed;top:16px;left:50%;transform:translateX(-50%);z-index:999999;max-width:92vw;width:380px;pointer-events:none;display:flex;flex-direction:column;gap:8px;";
				document.body.appendChild(container);
			}
		}
		// Dedupe if identical toast is already visible
		var existing = container.querySelectorAll("[data-toast-msg]");
		for (var i = 0; i < existing.length; i++) {
			if (existing[i].getAttribute("data-toast-msg") === msg) return;
		}
		var box = document.createElement("div");
		box.setAttribute("role", "alert");
		box.setAttribute("data-toast-msg", msg);
		box.style.cssText = "pointer-events:auto;background:#FEF2F2;border:1px solid #FECACA;color:#991B1B;border-radius:10px;padding:12px 14px;font-size:13px;line-height:1.4;box-shadow:0 4px 12px rgba(0,0,0,0.12);display:flex;align-items:flex-start;justify-content:space-between;gap:10px;";
		var textEl = document.createElement("span");
		textEl.textContent = msg;
		var closeBtn = document.createElement("button");
		closeBtn.type = "button";
		closeBtn.textContent = "\u00d7";
		closeBtn.setAttribute("aria-label", "Close");
		closeBtn.style.cssText = "background:none;border:none;color:#991B1B;font-size:16px;line-height:1;cursor:pointer;padding:0 2px;flex-shrink:0;";
		closeBtn.onclick = function () {
			if (box.parentNode) box.parentNode.removeChild(box);
		};
		box.appendChild(textEl);
		box.appendChild(closeBtn);
		container.appendChild(box);
		setTimeout(function () {
			if (box.parentNode) box.parentNode.removeChild(box);
		}, 15000);
	}

	function isMutatingFetch(input, init) {
		var method = (init && init.method ? String(init.method) : "GET").toUpperCase();
		if (method !== "POST" && method !== "PUT" && method !== "DELETE") return false;
		var url = typeof input === "string" ? input : (input && input.url) || "";
		if (url.indexOf("get_pwa_sync_stamp") !== -1 || url.indexOf("get_") !== -1) {
			if (url.indexOf("save") === -1 && url.indexOf("submit") === -1 && url.indexOf("cancel") === -1 && url.indexOf("workflow") === -1) {
				return false;
			}
		}
		return true;
	}

	var originalFetch = window.fetch;
	window.fetch = function (input, init) {
		var isMutating = isMutatingFetch(input, init);
		return originalFetch.apply(this, arguments).then(
			function (response) {
				if (isMutating) isRequestInFlight = false;
				if (!response.ok) {
					// Read a clone so the app's own response.text()/.json()
					// further down the chain still sees an unconsumed body.
					return response
						.clone()
						.text()
						.then(function (text) {
							var msg = extractServerMessage(text);
							lastServerMessage = msg;
							lastServerMessageAt = Date.now();
							if (msg) {
								setTimeout(function () {
									showFallbackErrorToast(msg);
								}, 250);
							}
							return response;
						})
						.catch(function () {
							lastServerMessage = null;
							return response;
						});
				}
				if (isMutating) {
					lastServerMessage = null;
				}
				return response;
			},
			function (err) {
				if (isMutating) isRequestInFlight = false;
				lastServerMessage = null;
				throw err;
			}
		);
	};

	function scanForGenericToasts() {
		var toastRoot = document.getElementById("frappeui-toast-root");
		if (!toastRoot) return;
		toastRoot.style.zIndex = "999999";

		var toastWrappers = toastRoot.querySelectorAll(".pointer-events-auto");
		var hasActiveAccurateError = false;

		for (var t = 0; t < toastWrappers.length; t++) {
			var wrapper = toastWrappers[t];
			var paragraphs = wrapper.querySelectorAll("p");
			for (var i = 0; i < paragraphs.length; i++) {
				var p = paragraphs[i];
				var text = (p.textContent || "").trim();

				if (isGenericToast(text)) {
					if (hasActiveAccurateError) {
						// Only one accurate error message should be shown: hide duplicate/generic toasts without mutating Vue DOM tree
						wrapper.style.display = "none";
						break;
					} else if (lastServerMessage && Date.now() - lastServerMessageAt < MESSAGE_TTL_MS) {
						p.textContent = lastServerMessage;
						hasActiveAccurateError = true;
					} else {
						wrapper.style.display = "none";
						break;
					}
				} else if (lastServerMessage && text === lastServerMessage.trim()) {
					if (hasActiveAccurateError) {
						wrapper.style.display = "none";
						break;
					}
					hasActiveAccurateError = true;
				}
			}
		}
	}

	var pending = null;
	function scheduleScan() {
		if (pending) return;
		pending = requestAnimationFrame(function () {
			pending = null;
			scanForGenericToasts();
		});
	}

	var observer = new MutationObserver(scheduleScan);
	observer.observe(document.body, { subtree: true, childList: true });

	window.addEventListener("unhandledrejection", function (ev) {
		var reason = ev && ev.reason;
		var msg = null;
		if (reason && reason.messages && reason.messages.length) {
			msg = stripHtml(reason.messages.join(" "));
		} else if (lastServerMessage && Date.now() - lastServerMessageAt < MESSAGE_TTL_MS) {
			msg = lastServerMessage;
		}
		if (msg) {
			setTimeout(function () {
				showFallbackErrorToast(msg);
			}, 100);
		}
	});
})();
</script>
"""


# RequestActionSheet.vue (the "My Requests" action sheet) shows Approve/Reject for a
# Leave Application whenever the viewer holds doctype/permlevel write access to the
# status field (Leave Approver/HR User role), never checking whether
# frappe.session.user is the specific document's leave_approver. So any
# Leave-Approver-role holder sees Approve/Reject on every pending Leave Application,
# not just ones assigned to them -- the backend rejects a resulting self-approval
# (see hrms_custom/overrides/leave_application.py) but otherwise doesn't stop it via
# this UI path. We can't touch apps/hrms, so this hides the buttons client-side.
#
# MECHANISM:
# - Session user: read from the "user_id" cookie, the same way the PWA's own
#   src/data/session.js does -- Frappe sets this cookie non-httponly specifically
#   for client-side reads.
# - Current document identity: RequestActionSheet.vue (and FormView.vue, harmlessly)
#   call frappe.client.get_doc_permissions with {doctype, docname} in the POST body on
#   every mount (uncached, always fires), so we intercept that request (not its
#   response) to learn which doc is on screen. Gating on doctype === "Leave
#   Application" here is what keeps this from touching Expense Claim's Approve/Reject
#   (same component, different approval field) or any workflow-driven Approve/Reject
#   for other doctypes (WorkflowActionSheet) -- Leave Application has no Frappe
#   Workflow configured, so that branch never applies to it.
# - leave_approver lookup: createDocumentResource caches by [doctype, name], so the
#   full-doc frappe.client.get fetch may not re-fire on a second view of the same
#   record. We opportunistically cache leave_approver from that response when it does
#   fire, and fall back to an explicit frappe.client.get_value call when it doesn't.
# - Fail-open: only hide once we have a *confirmed* mismatching leave_approver. While
#   the lookup is still pending, the buttons are left as-is rather than hidden, since
#   a false hide would block a real approver's only path to act, while a brief false
#   show only reproduces today's behavior for a moment.
#
# FRAGILITY: matches on the literal English button label "Approve" (untranslated PWA
# labels, same convention as GATE_JS/ERROR_TOAST_JS above). Re-check after any hrms
# app upgrade that changes RequestActionSheet.vue's structure or wording.
LEAVE_APPROVAL_GATE_JS = """
<script>
(function () {
	function getSessionUser() {
		var match = document.cookie.match(/(?:^|; )user_id=([^;]*)/);
		var user = match ? decodeURIComponent(match[1]) : null;
		return (user && user !== "Guest") ? user : null;
	}

	var currentDoc = { doctype: null, docname: null };
	var leaveApproverByName = {};
	var pendingApproverFetch = {};
	var lastSessionUser = getSessionUser();

	function resetCachesIfUserChanged() {
		var u = getSessionUser();
		if (u !== lastSessionUser) {
			lastSessionUser = u;
			currentDoc = { doctype: null, docname: null };
			leaveApproverByName = {};
			pendingApproverFetch = {};
		}
	}

	function parseJsonBody(init) {
		try {
			return init && init.body ? JSON.parse(init.body) : null;
		} catch (e) {
			return null;
		}
	}

	var originalFetch = window.fetch;
	window.fetch = function (input, init) {
		var url = typeof input === "string" ? input : (input && input.url) || "";

		if (url === "/api/method/frappe.client.get_doc_permissions") {
			var requestParams = parseJsonBody(init);
			if (requestParams) {
				currentDoc = {
					doctype: requestParams.doctype || null,
					docname: requestParams.docname || null,
				};
			}
		}

		return originalFetch.apply(this, arguments).then(function (response) {
			if (response.ok && url === "/api/method/frappe.client.get") {
				response
					.clone()
					.json()
					.then(function (data) {
						var doc = data && data.message;
						if (doc && doc.doctype === "Leave Application" && doc.name) {
							leaveApproverByName[doc.name] = doc.leave_approver || "";
						}
					})
					.catch(function () {});
			}
			return response;
		});
	};

	function fetchApproverIfNeeded(docname) {
		if (docname in leaveApproverByName) return;
		if (pendingApproverFetch[docname]) return;
		pendingApproverFetch[docname] = true;

		var csrfToken = window.csrf_token || (window.frappe && window.frappe.csrf_token) || "";
		originalFetch("/api/method/frappe.client.get_value", {
			method: "POST",
			headers: {
				"Content-Type": "application/json; charset=utf-8",
				"X-Frappe-CSRF-Token": csrfToken,
			},
			body: JSON.stringify({
				doctype: "Leave Application",
				fieldname: "leave_approver",
				filters: docname,
			}),
		})
			.then(function (r) {
				return r.json();
			})
			.then(function (data) {
				var value = data && data.message && data.message.leave_approver;
				leaveApproverByName[docname] = value || "";
				scheduleScan();
			})
			.catch(function () {
				delete pendingApproverFetch[docname];
			});
	}

	function findApprovalButtonsContainer() {
		var buttons = document.querySelectorAll("button");
		for (var i = 0; i < buttons.length; i++) {
			if (buttons[i].closest && (buttons[i].closest("[data-pwa-team-requests]") || buttons[i].closest("#comp-leave-detail-modal-container"))) continue;
			var text = (buttons[i].textContent || "").trim();
			if (text === "Approve") return buttons[i].parentElement;
		}
		return null;
	}

	function applyApprovalGate() {
		resetCachesIfUserChanged();
		if (currentDoc.doctype !== "Leave Application" || !currentDoc.docname) return;

		var container = findApprovalButtonsContainer();
		if (!container) return;

		var approver = leaveApproverByName[currentDoc.docname];
		if (approver === undefined) {
			fetchApproverIfNeeded(currentDoc.docname);
			return;
		}

		var sessionUser = getSessionUser();
		var mismatched = !sessionUser || approver !== sessionUser;
		container.style.display = mismatched ? "none" : "";
	}

	var pending = null;
	function scheduleScan() {
		if (pending) return;
		pending = requestAnimationFrame(function () {
			pending = null;
			applyApprovalGate();
		});
	}

	var observer = new MutationObserver(scheduleScan);
	observer.observe(document.body, { subtree: true, childList: true });
	scheduleScan();
})();
</script>
"""


# Attendance Request has a real Frappe Workflow ("Attendance Request Approval"), so
# its Approve/Reject buttons come from WorkflowActionSheet.vue via
# frappe.model.workflow.get_transitions, not RequestActionSheet.vue's generic
# status-field branch. That endpoint calls doc.check_permission("read") first, which
# already blocks a viewer whose User Permission scope doesn't reach this employee at
# all -- unlike Leave Application's RequestActionSheet.vue path, which only checked a
# role-level field permission with no per-document scoping, this doctype has no
# equivalent "wrong reach" gap to close.
#
# What IS still visible and wrong: both Approve/Reject transitions are configured
# with allow_self_approval=1 (see hrms_custom/fixtures/workflow.json), which
# deliberately bypasses Frappe's own workflow self-approval check
# (frappe.model.workflow.has_permission) AND the PWA's own client-side self filter
# (composables/workflow.js's getTransitions: `transition.allow_self_approval ||
# !isSelfApproval`). So an applicant who also holds the Leave Approver role (needed to
# be offered these transitions at all) sees Approve/Reject on their OWN pending
# request -- confirmed on the UAT bench: get_transitions() itself returns
# ['Approve', 'Reject'] for such a user viewing their own document, and
# has_permission(doc, "submit") is True (self-scope always covers your own employee),
# so a has_permission-only check would NOT catch this case. The backend
# (CustomAttendanceRequest.before_submit) already rejects the resulting
# self-approval, same as Leave Application -- this only hides the button.
#
# There is no per-document "assigned approver" field/share for this doctype (confirmed
# earlier), so "is this viewer authorized for this specific document" reduces to two
# checks: the has_permission(doc, "submit") result already returned by
# frappe.client.get_doc_permissions (kept as a defense-in-depth check, even though the
# read-permission gate above means it's rarely the thing that actually fires), and
# whether the viewer IS the document's own employee (the actual, confirmed-reachable
# gap), resolved via Employee.user_id the same way
# CustomAttendanceRequest.before_submit() does.
#
# KNOWN LIMITATION: only fixes the "My Requests" action-sheet rendering
# (RequestActionSheet.vue, view="actionSheet", <=2 actions -> Approve/Reject render as
# plain buttons). FormView.vue's WorkflowActionSheet always uses view="form", which
# shows a single "Actions" button that opens an <ion-action-sheet> -- an Ionic web
# component that renders its button list in a shadow root, not reachable by a
# light-DOM querySelectorAll. The detail-page path is not covered by this script;
# the backend block is what protects it.
#
# FRAGILITY: matches on the literal English button label "Approve", same convention as
# LEAVE_APPROVAL_GATE_JS above. Re-check after any hrms app upgrade that changes
# WorkflowActionSheet.vue's structure or wording.
ATTENDANCE_APPROVAL_GATE_JS = """
<script>
(function () {
	function getSessionUser() {
		var match = document.cookie.match(/(?:^|; )user_id=([^;]*)/);
		var user = match ? decodeURIComponent(match[1]) : null;
		return (user && user !== "Guest") ? user : null;
	}

	var currentDoc = { doctype: null, docname: null };
	var submitPermissionByName = {};
	var employeeCodeByName = {};
	var employeeUserByCode = {};
	var pendingEmployeeUserFetch = {};
	var lastAttSessionUser = getSessionUser();

	function resetAttCachesIfUserChanged() {
		var u = getSessionUser();
		if (u !== lastAttSessionUser) {
			lastAttSessionUser = u;
			currentDoc = { doctype: null, docname: null };
			submitPermissionByName = {};
			employeeCodeByName = {};
			employeeUserByCode = {};
			pendingEmployeeUserFetch = {};
		}
	}

	function parseJsonBody(init) {
		try {
			return init && init.body ? JSON.parse(init.body) : null;
		} catch (e) {
			return null;
		}
	}

	var originalFetch = window.fetch;
	window.fetch = function (input, init) {
		var url = typeof input === "string" ? input : (input && input.url) || "";
		var requestParams = null;

		if (url === "/api/method/frappe.client.get_doc_permissions") {
			requestParams = parseJsonBody(init);
			if (requestParams) {
				currentDoc = {
					doctype: requestParams.doctype || null,
					docname: requestParams.docname || null,
				};
			}
		}

		return originalFetch.apply(this, arguments).then(function (response) {
			if (!response.ok) return response;

			if (url === "/api/method/frappe.client.get_doc_permissions" && requestParams) {
				if (requestParams.doctype === "Attendance Request" && requestParams.docname) {
					var docname = requestParams.docname;
					response
						.clone()
						.json()
						.then(function (data) {
							var perms = data && data.message && data.message.permissions;
							submitPermissionByName[docname] = !!(perms && perms.submit);
							scheduleScan();
						})
						.catch(function () {});
				}
			}

			if (url === "/api/method/frappe.client.get") {
				response
					.clone()
					.json()
					.then(function (data) {
						var doc = data && data.message;
						if (doc && doc.doctype === "Attendance Request" && doc.name) {
							employeeCodeByName[doc.name] = doc.employee || "";
							scheduleScan();
						}
					})
					.catch(function () {});
			}

			return response;
		});
	};

	function fetchEmployeeUserIfNeeded(employeeCode) {
		if (employeeCode in employeeUserByCode) return;
		if (pendingEmployeeUserFetch[employeeCode]) return;
		pendingEmployeeUserFetch[employeeCode] = true;

		var csrfToken = window.csrf_token || (window.frappe && window.frappe.csrf_token) || "";
		originalFetch("/api/method/frappe.client.get_value", {
			method: "POST",
			headers: {
				"Content-Type": "application/json; charset=utf-8",
				"X-Frappe-CSRF-Token": csrfToken,
			},
			body: JSON.stringify({
				doctype: "Employee",
				fieldname: "user_id",
				filters: employeeCode,
			}),
		})
			.then(function (r) {
				return r.json();
			})
			.then(function (data) {
				var value = data && data.message && data.message.user_id;
				employeeUserByCode[employeeCode] = value || "";
				scheduleScan();
			})
			.catch(function () {
				delete pendingEmployeeUserFetch[employeeCode];
			});
	}

	function fetchEmployeeCodeIfNeeded(docname) {
		if (docname in employeeCodeByName) return;
		if (pendingEmployeeUserFetch["req:" + docname]) return;
		pendingEmployeeUserFetch["req:" + docname] = true;

		var csrfToken2 = window.csrf_token || (window.frappe && window.frappe.csrf_token) || "";
		originalFetch("/api/method/frappe.client.get_value", {
			method: "POST",
			headers: {
				"Content-Type": "application/json; charset=utf-8",
				"X-Frappe-CSRF-Token": csrfToken2,
			},
			body: JSON.stringify({
				doctype: "Attendance Request",
				fieldname: "employee",
				filters: docname,
			}),
		})
			.then(function (r) {
				return r.json();
			})
			.then(function (data) {
				var value = data && data.message && data.message.employee;
				employeeCodeByName[docname] = value || "";
				scheduleScan();
			})
			.catch(function () {
				delete pendingEmployeeUserFetch["req:" + docname];
			});
	}

	function findApprovalButtonsContainer() {
		var buttons = document.querySelectorAll("button");
		for (var i = 0; i < buttons.length; i++) {
			if (buttons[i].closest && (buttons[i].closest("[data-pwa-team-requests]") || buttons[i].closest("#comp-leave-detail-modal-container"))) continue;
			var text = (buttons[i].textContent || "").trim();
			if (text === "Approve") return buttons[i].parentElement;
		}
		return null;
	}

	function applyApprovalGate() {
		resetAttCachesIfUserChanged();
		var container = findApprovalButtonsContainer();
		if (!container) return;

		if (currentDoc.doctype !== "Attendance Request" || !currentDoc.docname) {
			if (currentDoc.doctype && currentDoc.doctype !== "Leave Application") {
				container.style.display = "";
			}
			return;
		}

		var docname = currentDoc.docname;

		var submitAllowed = submitPermissionByName[docname];
		if (submitAllowed === undefined) {
			container.style.display = "";
			return;
		}
		if (!submitAllowed) {
			container.style.display = "none";
			return;
		}

		var employeeCode = employeeCodeByName[docname];
		if (employeeCode === undefined) {
			fetchEmployeeCodeIfNeeded(docname);
			container.style.display = "";
			return;
		}

		var employeeUser = employeeUserByCode[employeeCode];
		if (employeeUser === undefined) {
			fetchEmployeeUserIfNeeded(employeeCode);
			container.style.display = "";
			return;
		}

		var sessionUser = getSessionUser();
		var isSelf = Boolean(sessionUser && employeeUser && sessionUser === employeeUser);
		container.style.display = isSelf ? "none" : "";
	}

	var pending = null;
	function scheduleScan() {
		if (pending) return;
		pending = requestAnimationFrame(function () {
			pending = null;
			applyApprovalGate();
		});
	}

	var observer = new MutationObserver(scheduleScan);
	observer.observe(document.body, { subtree: true, childList: true });
	scheduleScan();
})();
</script>
"""



HIDE_SHIFTS_JS = """
<script>
(function () {
	function hideShiftSections() {
		var headings = document.querySelectorAll("div.text-lg.text-gray-800.font-bold");
		for (var i = 0; i < headings.length; i++) {
			var h = headings[i];
			var text = (h.textContent || "").trim();
			if (text === "Upcoming Shifts" || text === "Recent Shift Requests") {
				var container = h.parentElement;
				if (container && container.id !== "app" && !container.classList.contains("flex-col")) {
					container.setAttribute("data-hide-shift-section", "true");
					container.style.display = "none";
				}
			}
		}

		var shiftBtns = document.querySelectorAll('a[href^="/hrms/shift-requests"]');
		for (var j = 0; j < shiftBtns.length; j++) {
			var btnParent = shiftBtns[j].parentElement;
			if (btnParent && btnParent.classList.contains("w-full")) {
				btnParent.setAttribute("data-hide-shift-section", "true");
				btnParent.style.display = "none";
			}
		}
	}

	var pending = null;
	function scheduleScan() {
		if (pending) return;
		pending = requestAnimationFrame(function () {
			pending = null;
			hideShiftSections();
		});
	}

	var observer = new MutationObserver(scheduleScan);
	observer.observe(document.body, { subtree: true, childList: true });
	scheduleScan();
})();
</script>
"""

CANCEL_PENDING_LEAVE_JS = r"""
<script>
(function () {
	function getSessionUser() {
		var match = document.cookie.match(/(?:^|; )user_id=([^;]*)/);
		var user = match ? decodeURIComponent(match[1]) : null;
		return (user && user !== "Guest") ? user : null;
	}

	var isApplicantByName = {};
	var pendingApplicantFetch = {};
	var lastCancelSessionUser = getSessionUser();

	function resetCancelCachesIfUserChanged() {
		var u = getSessionUser();
		if (u !== lastCancelSessionUser) {
			lastCancelSessionUser = u;
			isApplicantByName = {};
			pendingApplicantFetch = {};
		}
	}

	function fetchApplicantStatusIfNeeded(docname) {
		if (docname in isApplicantByName) return;
		if (pendingApplicantFetch[docname]) return;
		pendingApplicantFetch[docname] = true;

		var csrfToken = window.csrf_token || (window.frappe && window.frappe.csrf_token) || "";
		fetch("/api/method/hrms_custom.api.leave_application.get_doc_permissions", {
			method: "POST",
			headers: {
				"Content-Type": "application/json; charset=utf-8",
				"X-Frappe-CSRF-Token": csrfToken,
			},
			body: JSON.stringify({ doctype: "Leave Application", docname: docname }),
		})
			.then(function (r) {
				if (!r.ok) throw new Error("HTTP " + r.status);
				return r.json();
			})
			.then(function (data) {
				if (data && data.message) {
					isApplicantByName[docname] = Boolean(data.message.is_applicant);
					scheduleScan();
				}
			})
			.catch(function () {})
			.finally(function () {
				delete pendingApplicantFetch[docname];
			});
	}

	var originalFetch = window.fetch;
	window.fetch = function (input, init) {
		var url = typeof input === "string" ? input : (input && input.url) || "";
		var requestParams = null;
		try {
			if (init && init.body) requestParams = JSON.parse(init.body);
		} catch (e) {}

		return originalFetch.apply(this, arguments).then(function (response) {
			if (response.ok && requestParams && requestParams.docname) {
				if (url === "/api/method/frappe.client.get_doc_permissions" || url === "/api/method/hrms_custom.api.leave_application.get_doc_permissions") {
					var dn = requestParams.docname;
					response.clone().json().then(function (data) {
						if (data && data.message && data.message.is_applicant !== undefined) {
							isApplicantByName[dn] = Boolean(data.message.is_applicant);
							scheduleScan();
						}
					}).catch(function () {});
				}
			}
			return response;
		});
	};

	function doCancelLeave(docname, btn) {
		if (!confirm("Are you sure you want to cancel this leave application?")) return;

		if (btn) {
			btn.disabled = true;
			btn.innerText = "Cancelling...";
			btn.style.opacity = "0.7";
		}

		var headers = {
			"Content-Type": "application/json; charset=utf-8",
			"Accept": "application/json",
		};
		var token = window.csrf_token || (window.frappe && window.frappe.csrf_token);
		if (token) {
			headers["X-Frappe-CSRF-Token"] = token;
		}

		fetch("/api/method/hrms_custom.api.leave_application.cancel_pending_leave", {
			method: "POST",
			headers: headers,
			body: JSON.stringify({ name: docname }),
		})
			.then(function (res) {
				return res.json().then(function (data) {
					return { ok: res.ok, data: data };
				});
			})
			.then(function (res) {
				if (!res.ok) {
					var err = "Failed to cancel leave application";
					if (res.data && res.data._server_messages) {
						try {
							var parsed = JSON.parse(res.data._server_messages);
							err = JSON.parse(parsed[0]).message;
						} catch (e) {
							err = res.data._server_messages;
						}
					} else if (res.data && res.data.message) {
						err = res.data.message;
					}
					alert(err);
					if (btn) {
						btn.disabled = false;
						btn.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#dc2626" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" class="w-4 h-4"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg><span>Cancel</span>';
						btn.style.opacity = "1";
					}
					return;
				}

				var modal = document.querySelector("ion-modal");
				if (modal && typeof modal.dismiss === "function") {
					modal.dismiss();
				}

				if (window.location.pathname.indexOf("/hrms/leave-applications/") !== -1 || window.location.pathname.indexOf("/hrms/leave/") !== -1) {
					window.history.back();
				}

				setTimeout(function () {
					window.location.reload();
				}, 400);
			})
			.catch(function (err) {
				alert("Error: " + (err && err.message ? err.message : err));
				if (btn) {
					btn.disabled = false;
					btn.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#dc2626" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" class="w-4 h-4"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg><span>Cancel</span>';
					btn.style.opacity = "1";
				}
			});
	}

	function findLeaveSheet() {
		var allSpans = document.querySelectorAll("span");
		for (var i = 0; i < allSpans.length; i++) {
			var span = allSpans[i];
			if ((span.textContent || "").trim() === "Leave Application") {
				var sheet = span.closest(".bg-white");
				if (sheet) {
					var text = sheet.innerText || sheet.textContent || "";
					if (text.indexOf("HR-LAP-") !== -1) {
						return sheet;
					}
				}
			}
		}
		return null;
	}

	function applyCancelButtons() {
		resetCancelCachesIfUserChanged();
		// 1. RequestActionSheet modal
		var sheet = findLeaveSheet();
		if (sheet) {
			var text = sheet.innerText || sheet.textContent || "";
			var match = text.match(/HR-LAP-\d{4}-\d+/);
			var isPending = text.indexOf("Pending Approval") !== -1 || text.indexOf("Open") !== -1;
			var isNotPending = text.indexOf("Rejected") !== -1 || text.indexOf("Approved") !== -1 || text.indexOf("Cancelled") !== -1;

			var customBar = sheet.querySelector("[data-custom-cancel-bar]");
			var centerBtn = sheet.querySelector("[data-custom-leave-cancel-btn]");

			if (!match || isNotPending || !isPending) {
				// Status is not pending (e.g. Rejected) -- NEVER show cancel button!
				if (customBar) customBar.remove();
				if (centerBtn) centerBtn.remove();
				var allBtns = sheet.querySelectorAll("button");
				for (var b = 0; b < allBtns.length; b++) {
					var bText = (allBtns[b].textContent || "").trim();
					if (bText === "Cancel") {
						var parentBar = allBtns[b].closest(".sticky.bottom-0");
						if (parentBar) parentBar.style.display = "none";
						else allBtns[b].style.display = "none";
					}
				}
				return;
			}

			var docname = match[0];
			if (!(docname in isApplicantByName)) {
				fetchApplicantStatusIfNeeded(docname);
			}
			var isApplicant = isApplicantByName[docname];

			// If viewer is NOT the applicant (or is Leave Approver):
			// "keep only approve and reject, not cancel for leave approver, only applied person can cancel the leave"
			if (isApplicant === false) {
				if (customBar) customBar.remove();
				if (centerBtn) centerBtn.remove();
				var allBtns = sheet.querySelectorAll("button");
				for (var b = 0; b < allBtns.length; b++) {
					var bText = (allBtns[b].textContent || "").trim();
					if (bText === "Cancel") {
						allBtns[b].style.display = "none";
					}
				}
				return;
			}

			// ONLY when viewer IS the applicant AND leave is pending:
			if (isApplicant === true && isPending) {
				var existingActionsBar = sheet.querySelector(".sticky.bottom-0.border-t:not([data-custom-cancel-bar])");
				if (existingActionsBar) {
					var cBtn = existingActionsBar.querySelector("[data-custom-leave-cancel-btn]");
					if (cBtn) cBtn.remove();
				}

				if (!customBar) {
					customBar = document.createElement("div");
					customBar.setAttribute("data-custom-cancel-bar", "1");
					customBar.className = "flex w-full flex-row items-center justify-between gap-3 sticky bottom-0 border-t z-[100] p-4 bg-white";

					var cancelBtn = document.createElement("button");
					cancelBtn.type = "button";
					cancelBtn.setAttribute("data-custom-leave-cancel-btn", docname);
					cancelBtn.className = "w-full py-3 px-4 rounded-lg font-medium text-base inline-flex items-center justify-center gap-2 transition-colors cursor-pointer";
					cancelBtn.style.cssText = "background-color: #fee2e2; color: #dc2626; border: none;";
					cancelBtn.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#dc2626" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" class="w-4 h-4"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg><span>Cancel</span>';
					cancelBtn.onclick = function () { doCancelLeave(docname, cancelBtn); };

					customBar.appendChild(cancelBtn);
					sheet.appendChild(customBar);
				} else {
					var cancelBtn = customBar.querySelector("[data-custom-leave-cancel-btn]");
					if (cancelBtn && cancelBtn.getAttribute("data-custom-leave-cancel-btn") !== docname) {
						cancelBtn.setAttribute("data-custom-leave-cancel-btn", docname);
						cancelBtn.onclick = function () { doCancelLeave(docname, cancelBtn); };
					}
				}
			}
		}

		// 2. FormView detail view (/hrms/leave-applications/<name> or /hrms/leave/<name>)
		var p = window.location.pathname;
		if ((p.indexOf("/hrms/leave-applications/") !== -1 || p.indexOf("/hrms/leave/") !== -1) && p.indexOf("/new") === -1) {
			var m = p.match(/\/hrms\/leave(?:-applications)?\/([^\/?#]+)/);
			if (m && m[1]) {
				var formDocname = decodeURIComponent(m[1]);
				if (!(formDocname in isApplicantByName)) {
					fetchApplicantStatusIfNeeded(formDocname);
				}
				var isApp = isApplicantByName[formDocname];
				var bodyText = document.body.innerText || "";
				var formIsPending = bodyText.indexOf("Pending Approval") !== -1 || bodyText.indexOf("Open") !== -1;
				var existingBtn = document.querySelector("[data-custom-form-cancel-btn]");

				if (!formIsPending || isApp === false) {
					if (existingBtn) existingBtn.remove();
					return;
				}

				var formBottom = document.querySelector(".standalone\\:pb-safe-bottom.sticky.bottom-0") || document.querySelector("div.sticky.bottom-0.border-t");
				if (formBottom && !existingBtn && isApp === true && formIsPending) {
					var formBtn = document.createElement("button");
					formBtn.type = "button";
					formBtn.setAttribute("data-custom-form-cancel-btn", formDocname);
					formBtn.className = "w-full rounded py-4 text-base font-medium inline-flex items-center justify-center gap-2 transition-colors cursor-pointer mb-3";
					formBtn.style.cssText = "background-color: #fee2e2; color: #dc2626; border: none;";
					formBtn.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#dc2626" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" class="w-4 h-4"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg><span>Cancel Leave</span>';
					formBtn.onclick = function () { doCancelLeave(formDocname, formBtn); };
					formBottom.insertBefore(formBtn, formBottom.firstChild);
				}
			}
		}
	}

	var pending = null;
	function scheduleScan() {
		if (pending) return;
		pending = requestAnimationFrame(function () {
			pending = null;
			applyCancelButtons();
		});
	}

	var observer = new MutationObserver(scheduleScan);
	observer.observe(document.body, { subtree: true, childList: true, characterData: true });
	scheduleScan();
	setInterval(scheduleScan, 500);
})();
</script>
"""

OPTIONAL_LEAVE_PWA_JS = r"""
<script>
(function () {
	var optionalLeaveTypes = {{ optional_leave_types_json }};

	function findHalfDayContainer() {
		var elements = document.querySelectorAll("span, label, div");
		for (var i = 0; i < elements.length; i++) {
			var el = elements[i];
			if ((el.textContent || "").trim() === "Half Day") {
				var container = el.closest(".flex-col");
				if (container && container.querySelector('input[type="checkbox"]')) {
					return container;
				}
			}
		}
		return null;
	}

	function getLeaveTypeInputValue() {
		var inputs = document.querySelectorAll("input");
		for (var i = 0; i < inputs.length; i++) {
			var p = inputs[i].getAttribute("placeholder") || "";
			if (p.indexOf("Leave Type") !== -1) {
				return (inputs[i].value || "").trim();
			}
		}
		return "";
	}

	function handleOptionalLeaveForm() {
		var p = window.location.pathname;
		if (p.indexOf("/hrms/leave-applications/") === -1 && p.indexOf("/hrms/leave/") === -1) return;

		var selectedType = getLeaveTypeInputValue();
		var halfDayEl = findHalfDayContainer();
		if (!halfDayEl) return;

		var isOptional = optionalLeaveTypes.indexOf(selectedType) !== -1;
		if (isOptional) {
			halfDayEl.style.display = "none";
			var cb = halfDayEl.querySelector('input[type="checkbox"]');
			if (cb && cb.checked) {
				cb.click();
			}
		} else {
			halfDayEl.style.display = "";
		}
	}

	var pending = null;
	function scheduleScan() {
		if (pending) return;
		pending = requestAnimationFrame(function () {
			pending = null;
			handleOptionalLeaveForm();
		});
	}

	var observer = new MutationObserver(scheduleScan);
	observer.observe(document.body, { subtree: true, childList: true, characterData: true });
	scheduleScan();
	setInterval(scheduleScan, 500);
})();
</script>
"""

ATTENDANCE_CHECKINS_PWA_JS = """
<script>
(function () {
	var punchesByKey = {};
	var pendingByKey = {};
	var activeReq = null;

	function parseJsonBody(init) {
		try {
			return init && init.body ? JSON.parse(init.body) : null;
		} catch (e) {
			return null;
		}
	}

	var originalFetch = window.fetch;
	window.fetch = function (input, init) {
		var url = typeof input === "string" ? input : (input && input.url) || "";
		return originalFetch.apply(this, arguments).then(function (response) {
			if (response.ok && url === "/api/method/frappe.client.get") {
				response
					.clone()
					.json()
					.then(function (data) {
						var doc = data && data.message;
						if (doc && doc.doctype === "Attendance Request" && doc.employee && doc.from_date) {
							activeReq = {
								name: doc.name,
								employee: doc.employee,
								reason: doc.reason || "",
								from_date: doc.from_date,
								to_date: doc.to_date || doc.from_date,
								from_time: doc.custom_from_time || "",
								to_time: doc.custom_to_time || "",
								perm_from_time: doc.custom_permission_from_time || "",
								perm_to_time: doc.custom_permission_to_time || "",
								half_day: doc.half_day ? 1 : 0,
							};
							fetchPunchesIfNeeded(activeReq);
							scheduleRender();
						}
					})
					.catch(function () {});
			}
			return response;
		});
	};

	function getKey(req) {
		return req.employee + "|" + req.from_date + "|" + req.to_date;
	}

	function fetchPunchesIfNeeded(req) {
		var key = getKey(req);
		if (key in punchesByKey || pendingByKey[key]) return;
		pendingByKey[key] = true;

		var csrfToken = window.csrf_token || (window.frappe && window.frappe.csrf_token) || "";
		originalFetch("/api/method/hrms_custom.overrides.attendance_request.get_attendance_request_checkins", {
			method: "POST",
			headers: {
				"Content-Type": "application/json; charset=utf-8",
				"X-Frappe-CSRF-Token": csrfToken,
			},
			body: JSON.stringify({
				employee: req.employee,
				from_date: req.from_date,
				to_date: req.to_date,
			}),
		})
			.then(function (r) {
				return r.json();
			})
			.then(function (data) {
				punchesByKey[key] = (data && data.message) || [];
				scheduleRender();
			})
			.catch(function () {
				delete pendingByKey[key];
			});
	}

	function fmtTime12h(raw) {
		if (!raw) return "";
		var s = String(raw).trim();
		var timePart = s.indexOf(" ") !== -1 ? s.split(" ")[1] : s;
		var parts = timePart.split(":");
		if (parts.length < 2) return s;
		var h = parseInt(parts[0], 10);
		var m = parts[1];
		if (isNaN(h)) return s;
		var ampm = h >= 12 ? "PM" : "AM";
		var h12 = h % 12;
		if (h12 === 0) h12 = 12;
		return (h12 < 10 ? "0" + h12 : String(h12)) + ":" + m + " " + ampm;
	}

	function resolveAppliedTime(req) {
		if (!req) return "";
		var reason = req.reason || "";
		if (reason === "Work From Home" || reason === "WFH") return "";
		if (req.from_time && req.to_time) {
			return fmtTime12h(req.from_time) + " – " + fmtTime12h(req.to_time);
		}
		if (req.perm_from_time && req.perm_to_time) {
			return fmtTime12h(req.perm_from_time) + " – " + fmtTime12h(req.perm_to_time);
		}
		return "";
	}

	function escapeHtml(str) {
		var div = document.createElement("div");
		div.textContent = str || "";
		return div.innerHTML;
	}

	function renderPunchesBanner() {
		var isArqPage = window.location.pathname.indexOf("/hrms/attendance-request") !== -1;
		if (!isArqPage) {
			document.querySelectorAll("#aionion-arq-punches").forEach(function (el) {
				if (!el.closest("ion-modal")) el.remove();
			});
		}
		if (!activeReq) return;
		var key = getKey(activeReq);
		if (!(key in punchesByKey)) return;

		var sheet = document.querySelector("ion-modal .ion-page, .ion-page");
		var targetParent = null;
		if (isArqPage) {
			targetParent = document.querySelector("ion-content form, ion-content .p-4");
		} else {
			var modal = document.querySelector("ion-modal");
			if (modal && modal.textContent && modal.textContent.indexOf(activeReq.name) !== -1) {
				targetParent = modal.querySelector(".overflow-y-auto, .p-4, .flex-col");
			}
		}
		if (!targetParent) return;

		var fullKey = key + "|" + activeReq.name + "|" + (activeReq.from_time || "") + "|" + (activeReq.perm_from_time || "") + "|" + (activeReq.half_day || 0);
		var existing = targetParent.querySelector("#aionion-arq-punches");
		if (existing && existing.getAttribute("data-key") === fullKey) return;
		if (existing) existing.remove();

		var punches = punchesByKey[key];
		var box = document.createElement("div");
		box.id = "aionion-arq-punches";
		box.setAttribute("data-key", fullKey);
		box.style.cssText = "margin:8px 0;padding:10px 12px;border-radius:8px;background:#f8fafc;border:1px solid #e2e8f0;font-size:12px;color:#1e293b;";

		var html = [];
		if (activeReq.half_day) {
			html.push("<div style='margin-bottom:6px;padding:6px 8px;border-radius:6px;background:#fff7ed;border:1px solid #fdba74;color:#9a3412;'><strong>Half Day Request:</strong> Covered hours (excluding auto-closed checkouts) are below the full-day threshold.</div>");
		}
		if (!punches.length) {
			html.push("<div><strong>Recorded Punches (" + escapeHtml(activeReq.from_date) + "):</strong> None</div>");
		} else {
			var items = punches
				.map(function (p) {
					var t = fmtTime12h(p.time);
					var tag = p.custom_auto_closed ? " <span style='color:#b45309;font-weight:600;'>(Auto)</span>" : "";
					return "<div><b>" + escapeHtml(p.log_type) + "</b>: " + escapeHtml(t) + tag + "</div>";
				})
				.join("");
			html.push("<div style='font-weight:600;margin-bottom:4px;'>Recorded Punches (" + escapeHtml(activeReq.from_date) + ")</div>" + items);
		}
		var appliedTime = resolveAppliedTime(activeReq);
		if (appliedTime) {
			html.push("<div style='margin-top:6px;padding-top:6px;border-top:1px solid #e2e8f0;color:#1d4ed8;'><strong>Applied Time:</strong> " + escapeHtml(appliedTime) + "</div>");
		}
		box.innerHTML = html.join("");
		targetParent.insertBefore(box, targetParent.firstChild);
	}

	function syncFromToTimeFields() {
		if (window.location.pathname.indexOf("/hrms/attendance-requests") === -1) return;
		var wrappers = document.querySelectorAll("div.flex.flex-col");
		var selectedReason = "";
		for (var i = 0; i < wrappers.length; i++) {
			var lbl = wrappers[i].querySelector("span");
			if (!lbl) continue;
			var t = (lbl.textContent || "").trim();
			if (t === "Request Type" || t === "Reason") {
				var inp = wrappers[i].querySelector("input");
				var btn = wrappers[i].querySelector("button");
				selectedReason = ((inp && inp.value) || (btn && btn.textContent) || "").trim();
			}
		}
		var showTimes = (selectedReason === "Regularization" || selectedReason === "On Duty");
		for (var j = 0; j < wrappers.length; j++) {
			var span = wrappers[j].querySelector("span");
			if (!span) continue;
			var label = (span.textContent || "").trim();
			if (label === "From Time" || label === "To Time") {
				wrappers[j].style.display = showTimes ? "" : "none";
				var timeInput = wrappers[j].querySelector("input");
				if (timeInput && timeInput.type !== "time") {
					timeInput.type = "time";
				}
			}
		}
	}

	var pending = null;
	function scheduleRender() {
		if (pending) return;
		pending = requestAnimationFrame(function () {
			pending = null;
			renderPunchesBanner();
			syncFromToTimeFields();
		});
	}

	var observer = new MutationObserver(scheduleRender);
	observer.observe(document.body, { subtree: true, childList: true });
	setInterval(syncFromToTimeFields, 300);
})();
</script>
"""


def _get_team_attendance_js():
	try:
		js_path = frappe.get_app_path("hrms_custom", "public", "js", "team_attendance_pwa.js")
		with open(js_path, "r", encoding="utf-8") as f:
			code = f.read()
		return f"<script>\n{code}\n</script>"
	except Exception:
		return ""



def _get_compensatory_leave_js():
	try:
		js_path = frappe.get_app_path("hrms_custom", "public", "js", "compensatory_leave_pwa.js")
		with open(js_path, "r", encoding="utf-8") as f:
			code = f.read()
		return f"<script>\n{code}\n</script>"
	except Exception:
		return ""


def _get_pwa_refresh_sync_js():
	try:
		js_path = frappe.get_app_path("hrms_custom", "public", "js", "pwa_refresh_sync.js")
		with open(js_path, "r", encoding="utf-8") as f:
			code = f.read()
		return f"<script>\n{code}\n</script>"
	except Exception:
		return ""


def get_context(context):
	ctx = stock_get_context(context)

	optional_leaves = frappe.get_all(
		"Leave Type", filters={"is_optional_leave": 1}, pluck="name"
	)
	ctx.optional_leave_types_json = frappe.as_json(optional_leaves, indent=None)

	if hasattr(ctx, "boot") and isinstance(ctx.boot, dict):
		if "__messages" not in ctx.boot or not isinstance(ctx.boot["__messages"], dict):
			ctx.boot["__messages"] = {}
		ctx.boot["__messages"]["Open:Leave Application"] = "Pending Approval"
		ctx.boot["__messages"]["Open"] = "Pending Approval"
		ctx.boot["__messages"]["Frappe HR"] = "Aionion HR"
		ctx.boot["__messages"]["Login to Frappe HR"] = "Login to Aionion HR"
		ctx.boot["__messages"]["Install Frappe HR"] = "Install Aionion HR"

	stock_path = frappe.get_app_path("hrms", "www", "hrms.html")
	with open(stock_path, "r") as f:
		html = f.read()

	html = re.sub(r"<title>[^<]*Frappe HR[^<]*</title>", "<title>Aionion HR</title>", html, flags=re.IGNORECASE)
	html = re.sub(r'content=(["\'])Frappe HR\1', 'content="Aionion HR"', html, flags=re.IGNORECASE)
	html = re.sub(
		r'<link[^>]*rel=["\']manifest["\'][^>]*>',
		'<link rel="manifest" href="/api/method/hrms_custom.api.pwa_sync.get_webmanifest?v=2">',
		html,
		flags=re.IGNORECASE,
	)
	html = html.replace("</head>", HIDE_CSS + "</head>")
	html = html.replace(
		"frappe.boot = {{ boot }}",
		'frappe.boot = {{ boot }}\n\t\t\tif (!window.frappe) window.frappe = Object();\n\t\t\tif (!window.frappe.boot) window.frappe.boot = Object();\n\t\t\tif (!window.frappe.boot["__messages"]) window.frappe.boot["__messages"] = Object();\n\t\t\twindow.frappe.boot["__messages"]["Open:Leave Application"] = "Pending Approval";\n\t\t\twindow.frappe.boot["__messages"]["Open"] = "Pending Approval";\n\t\t\twindow.frappe.boot["__messages"]["Frappe HR"] = "Aionion HR";\n\t\t\twindow.frappe.boot["__messages"]["Login to Frappe HR"] = "Login to Aionion HR";\n\t\t\twindow.frappe.boot["__messages"]["Install Frappe HR"] = "Install Aionion HR";',
	)
	html = html.replace(
		"</body>",
		GATE_JS + ERROR_TOAST_JS + LEAVE_APPROVAL_GATE_JS + ATTENDANCE_APPROVAL_GATE_JS + ATTENDANCE_CHECKINS_PWA_JS + HIDE_SHIFTS_JS + CANCEL_PENDING_LEAVE_JS + OPTIONAL_LEAVE_PWA_JS + "</body>",
	)

	rendered = frappe.render_template(html, ctx)
	ctx.stock_html = rendered.replace(
		"</body>",
		_get_team_attendance_js() + _get_compensatory_leave_js() + _get_pwa_refresh_sync_js() + "</body>",
	)
	return ctx
