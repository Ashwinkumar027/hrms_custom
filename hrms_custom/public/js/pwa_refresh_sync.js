
// Aionion HR Mobile PWA Native Sync, Pull-to-Refresh, Calendar, Team Requests, Salary Privacy & UI Overhaul
(function () {
	var STAMP_STORAGE_KEY = "aionion_pwa_last_stamp";
	var INSTALL_DISMISSED_KEY = "aionion_install_dismissed";
	var currentStamp = null;
	var latestSummary = null;
	var isSyncing = false;
	var syncSuccessFlash = false;
	var hasNewUpdates = false;
	var pollTimer = null;

	// Salary Privacy State (Default ON, Scoped Strictly to Salary Section)
	var salaryHidden = true;
	var salaryTextRawMap = typeof WeakMap !== "undefined" ? new WeakMap() : null;

	// Team Requests State
	var teamReqData = null;
	var teamReqLoading = false;
	var teamReqTypeFilter = "All";
	var teamReqStatusFilter = "Pending";
	var teamReqSort = "newest";
	var teamReqSearch = "";
	var teamReqSearchTimer = null;

	// Date-Wise Check-In History State
	var checkinHistoryDays = [];
	var checkinHistoryHasMore = false;
	var checkinHistoryLoading = false;
	var checkinHistoryLoadedOnce = false;

	// Attendance Cycle State
	var attCycleRefDate = null;
	var attCycleData = null;
	var attCycleLoading = false;
	var attActiveLegend = null;

	// Notifications Filter State
	var notifFilter = "all"; // "all" | "unread"

	// Employee Info Cache for Profile Header
	var cachedEmpInfo = null;
	var empInfoPending = false;

	// Rejection Reasons Cache for My Requests Modal
	var myRejectionReasons = {};
	var myRejectionReasonsLoaded = false;
	var myRejectionReasonsLoading = false;

	function escapeHtml(val) {
		if (val === null || val === undefined) return "";
		return String(val)
			.replace(/&/g, "&amp;")
			.replace(/</g, "&lt;")
			.replace(/>/g, "&gt;")
			.replace(/"/g, "&quot;")
			.replace(/'/g, "&#39;");
	}

	function getCsrf() {
		return window.csrf_token || (window.frappe && window.frappe.csrf_token) || "";
	}

	function getPath() {
		return (window.location && window.location.pathname) || "";
	}

	function isLoginRoute() {
		return getPath().indexOf("/hrms/login") !== -1;
	}

	function isSalaryDashboardRoute() {
		return getPath().indexOf("/hrms/dashboard/salary-slips") !== -1;
	}

	function isSalaryDetailRoute() {
		return /\/hrms\/salary-slips\/.+/.test(getPath());
	}

	function isSalaryRoute() {
		return isSalaryDashboardRoute() || isSalaryDetailRoute();
	}

	function isAttendanceDashboardRoute() {
		return getPath().indexOf("/hrms/dashboard/attendance") !== -1;
	}

	function isLeavesDashboardRoute() {
		return getPath().indexOf("/hrms/dashboard/leaves") !== -1;
	}

	function isNotificationsRoute() {
		return getPath().indexOf("/hrms/notifications") !== -1;
	}

	function isProfileRoute() {
		return getPath().indexOf("/hrms/profile") !== -1;
	}

	function isHomeRoute() {
		var p = getPath();
		return p === "/hrms" || p === "/hrms/" || p.indexOf("/hrms/dashboard/home") !== -1 || p === "/hrms/home";
	}

	function isCheckinHistoryRoute() {
		return getPath().indexOf("/hrms/employee-checkins") !== -1;
	}

	function isFormRoute() {
		return getPath().indexOf("/new") !== -1 || getPath().indexOf("-request") !== -1;
	}

	function isLeaveListRoute() {
		return getPath().indexOf("/hrms/leave-applications") !== -1;
	}

	// Leave Application Applied Date Cache (for My Requests / Recent Leaves / Leave List)
	var MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
	var leaveAppliedByName = {};
	var leaveAppliedBySig = {};
	var myLeavesFetchStarted = false;

	function parseYmdParts(raw) {
		if (!raw) return null;
		var m = String(raw).match(/(\d{4})-(\d{2})-(\d{2})/);
		if (!m) return null;
		return { y: parseInt(m[1], 10), m: parseInt(m[2], 10) - 1, d: parseInt(m[3], 10) };
	}

	function formatAppliedDateShort(rawDate) {
		var p = parseYmdParts(rawDate);
		if (!p || p.m < 0 || p.m > 11) return "";
		var dd = (p.d < 10 ? "0" + p.d : String(p.d)) + " " + MONTHS_SHORT[p.m];
		var curYear = new Date().getFullYear();
		return p.y === curYear ? dd : (dd + " " + p.y);
	}

	function formatLeaveDatesMatch(fromDate, toDate) {
		var f = parseYmdParts(fromDate);
		if (!f || f.m < 0 || f.m > 11) return "";
		var fStr = f.d + " " + MONTHS_SHORT[f.m];
		if (!toDate || String(fromDate).slice(0, 10) === String(toDate).slice(0, 10)) return fStr;
		var t = parseYmdParts(toDate);
		if (!t || t.m < 0 || t.m > 11) return fStr;
		return fStr + " - " + t.d + " " + MONTHS_SHORT[t.m];
	}

	function normalizeLeaveSig(leaveType, datesTxt, daysNum) {
		var normDates = String(datesTxt || "").replace(/\s+/g, " ").replace(/\b0(\d)\b/g, "$1").trim();
		return [String(leaveType || "").trim(), normDates, String(Number(daysNum || 0))].join("|");
	}

	function ingestLeaveApplications(rows) {
		if (!Array.isArray(rows)) return;
		var added = false;
		for (var i = 0; i < rows.length; i++) {
			var r = rows[i];
			if (!r || (!r.posting_date && !r.creation)) continue;
			var lbl = formatAppliedDateShort(r.posting_date || r.creation);
			if (!lbl) continue;
			if (r.name && leaveAppliedByName[r.name] !== lbl) {
				leaveAppliedByName[r.name] = lbl;
				added = true;
			}
			if (r.leave_type && r.from_date) {
				var sig = normalizeLeaveSig(r.leave_type, formatLeaveDatesMatch(r.from_date, r.to_date), r.total_leave_days);
				if (leaveAppliedBySig[sig] !== lbl) {
					leaveAppliedBySig[sig] = lbl;
					added = true;
				}
			}
		}
		if (added) scheduleScan();
	}

	try {
		var cachedLeaves = localStorage.getItem("hrms:my_leaves");
		if (cachedLeaves) {
			var parsedLeaves = JSON.parse(cachedLeaves);
			if (Array.isArray(parsedLeaves)) ingestLeaveApplications(parsedLeaves);
			else if (parsedLeaves && Array.isArray(parsedLeaves.data)) ingestLeaveApplications(parsedLeaves.data);
		}
	} catch (e) { }

	function getVisibleIonContent(expectedText) {
		var all = document.querySelectorAll("ion-content");
		var visible = [];
		for (var i = 0; i < all.length; i++) {
			var el = all[i];
			if (el.closest && el.closest(".ion-page-hidden")) continue;
			var page = el.closest && el.closest(".ion-page");
			if (page && page.classList.contains("ion-page-hidden")) continue;
			if (el.offsetParent === null && (!page || page.style.display === "none")) continue;
			visible.push(el);
		}
		if (expectedText) {
			for (var j = visible.length - 1; j >= 0; j--) {
				if ((visible[j].textContent || "").indexOf(expectedText) !== -1) {
					return visible[j];
				}
			}
		}
		return visible.length ? visible[visible.length - 1] : document.querySelector("ion-content");
	}

	// =========================================================================
	// 1. AIONION HR BRANDING GUARD (/hrms/login, Install Popup & Title)
	// =========================================================================
	var isApplyingBrand = false;
	var BRAND_MAP = {
		"Login to Frappe HR": "Login to Aionion HR",
		"Install Frappe HR": "Install Aionion HR",
		"Frappe HR": "Aionion HR",
	};

	function applyAionionBranding() {
		if (isApplyingBrand) return;
		isApplyingBrand = true;
		try {
			if (document.title && document.title.indexOf("Frappe HR") !== -1) {
				document.title = document.title.replace(/Frappe HR/g, "Aionion HR");
			}
			if (!document.body) return;
			var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null, false);
			var node;
			while ((node = walker.nextNode())) {
				var parent = node.parentElement;
				if (!parent) continue;
				var tag = parent.tagName;
				if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || tag === "SCRIPT" || tag === "STYLE") continue;
				if (parent.closest && parent.closest("[contenteditable]")) continue;
				var raw = node.nodeValue;
				if (!raw || raw.indexOf("Frappe HR") === -1) continue;
				var trimmed = raw.trim();
				if (BRAND_MAP[trimmed]) {
					node.nodeValue = raw.replace(trimmed, BRAND_MAP[trimmed]);
				} else {
					node.nodeValue = raw.replace(/Frappe HR/g, "Aionion HR");
				}
			}
		} finally {
			isApplyingBrand = false;
		}
	}

	// =========================================================================
	// 2. PERSISTENT INSTALL PROMPT DISMISSAL (#modals & #popovers)
	// =========================================================================
	function handleInstallPromptDismissal() {
		var dismissed = false;
		try { dismissed = localStorage.getItem(INSTALL_DISMISSED_KEY) === "1"; } catch (e) { }

		var containers = [document.getElementById("modals"), document.getElementById("popovers")];
		for (var i = 0; i < containers.length; i++) {
			var root = containers[i];
			if (!root) continue;
			var txt = root.textContent || "";
			if (txt.indexOf("Install Frappe HR") === -1 && txt.indexOf("Install Aionion HR") === -1 && txt.indexOf("Add to Home Screen") === -1) {
				continue;
			}
			if (dismissed) {
				root.querySelectorAll("[role='dialog'], .fixed, .drop-shadow-xl").forEach(function (el) {
					if ((el.textContent || "").indexOf("Install") !== -1 || (el.textContent || "").indexOf("Home Screen") !== -1) {
						el.style.display = "none";
					}
				});
				continue;
			}
			root.querySelectorAll("button, svg, [aria-label='Close']").forEach(function (btn) {
				if (btn.getAttribute("data-aion-dismiss-wired") === "1") return;
				var label = (btn.textContent || "").trim();
				var isCloseIcon = btn.tagName === "svg" || label === "" || label === "×" || label === "✕";
				if (isCloseIcon) {
					btn.setAttribute("data-aion-dismiss-wired", "1");
					btn.addEventListener("click", function () {
						try { localStorage.setItem(INSTALL_DISMISSED_KEY, "1"); } catch (e) { }
					});
				}
			});
		}
	}

	// =========================================================================
	// 3. NATIVE CACHE-CLEAR SYNC, PULL-TO-REFRESH & 30s BACKGROUND SYNC
	// =========================================================================
	function performFullSyncReload(skipReload) {
		if (isSyncing) return;
		isSyncing = true;
		hasNewUpdates = false;
		renderSyncButtonState();
		renderUpdatePill();

		try {
			if (currentStamp) localStorage.setItem(STAMP_STORAGE_KEY, currentStamp);
			var lsKeys = [];
			for (var i = 0; i < localStorage.length; i++) {
				var k = localStorage.key(i);
				if (k && (k.indexOf("hrms:") === 0 || k.indexOf("frappe-ui") === 0)) lsKeys.push(k);
			}
			lsKeys.forEach(function (k) { localStorage.removeItem(k); });
		} catch (e) { }

		try {
			var ssKeys = [];
			for (var j = 0; j < sessionStorage.length; j++) {
				var sk = sessionStorage.key(j);
				if (sk && sk.indexOf("hrms:") === 0) ssKeys.push(sk);
			}
			ssKeys.forEach(function (k) { sessionStorage.removeItem(k); });
		} catch (e) { }

		var cacheTask = Promise.resolve();
		if (window.caches && caches.keys) {
			cacheTask = caches.keys().then(function (names) {
				return Promise.all(
					names.map(function (name) {
						if (name.indexOf("precache") !== -1 || name.indexOf("workbox") !== -1) {
							return caches.open(name).then(function (cache) {
								return cache.keys().then(function (reqs) {
									return Promise.all(
										reqs.map(function (req) {
											var u = req.url || "";
											if (u.indexOf("/assets/hrms/frontend/assets/") !== -1) return Promise.resolve();
											return cache.delete(req);
										})
									);
								});
							});
						}
						return caches.delete(name);
					})
				);
			}).catch(function () { });
		}

		var swTask = Promise.resolve();
		if (navigator.serviceWorker && navigator.serviceWorker.getRegistrations) {
			swTask = navigator.serviceWorker.getRegistrations().then(function (regs) {
				return Promise.all(regs.map(function (r) { return r.update().catch(function () { }); }));
			}).catch(function () { });
		}

		window.dispatchEvent(new Event("hrms:refresh-data"));
		attCycleData = null;
		teamReqData = null;

		Promise.all([cacheTask, swTask]).then(function () {
			isSyncing = false;
			syncSuccessFlash = true;
			renderSyncButtonState();
			setTimeout(function () {
				syncSuccessFlash = false;
				renderSyncButtonState();
				if (!skipReload) {
					window.location.reload();
				}
			}, 320);
		});
	}

	function checkSyncStamp(fromUserAction) {
		if (isLoginRoute()) return;
		var cookieMatch = document.cookie.match(/(?:^|; )user_id=([^;]*)/);
		var user = cookieMatch ? decodeURIComponent(cookieMatch[1]) : "";
		if (!user || user === "Guest") return;

		fetch("/api/method/hrms_custom.api.pwa_sync.get_pwa_sync_stamp", {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-Frappe-CSRF-Token": getCsrf(),
			},
		})
			.then(function (r) { return r.ok ? r.json() : null; })
			.then(function (res) {
				var msg = res && res.message;
				if (!msg || !msg.stamp) return;
				latestSummary = msg;
				updateTeamRequestsBadge(msg.pending_team_count || 0);
				syncHomeCheckinCard();

				var prevSeen = null;
				try { prevSeen = localStorage.getItem(STAMP_STORAGE_KEY); } catch (e) { }
				if (!currentStamp) {
					currentStamp = msg.stamp;
					try { localStorage.setItem(STAMP_STORAGE_KEY, msg.stamp); } catch (e) { }
				} else if (msg.stamp !== currentStamp && msg.stamp !== prevSeen) {
					currentStamp = msg.stamp;
					var busy = isFormRoute() ||
						Boolean(document.querySelector("dialog[open], ion-modal")) ||
						Boolean(document.activeElement && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName));
					if (fromUserAction && !busy) {
						hasNewUpdates = false;
						window.dispatchEvent(new Event("hrms:refresh-data"));
						if (isHomeRoute()) loadTeamRequestsData();
						if (isAttendanceDashboardRoute()) loadAttendanceCycleSummary();
					} else {
						hasNewUpdates = true;
						renderUpdatePill();
					}
				}
			})
			.catch(function () { });
	}

	function renderSyncButtonState() {
		var btn = document.getElementById("aion-header-sync-btn");
		if (!btn) return;
		if (syncSuccessFlash) {
			btn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#059669" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>';
			return;
		}
		btn.innerHTML = '<svg class="' + (isSyncing ? "aion-spin" : "") + '" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="' + (isSyncing ? "#2563eb" : "#475569") + '" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/></svg>';
	}

	function ensureHeaderSyncButton() {
		if (isLoginRoute()) return;
		if (document.getElementById("aion-header-sync-btn")) return;

		var notifLink = document.querySelector('a[href*="/hrms/notifications"], ion-header a[href*="notifications"], header a[href*="notifications"]');
		if (!notifLink || !notifLink.parentElement) return;

		var btn = document.createElement("button");
		btn.id = "aion-header-sync-btn";
		btn.type = "button";
		btn.title = "Sync & Refresh";
		btn.setAttribute("aria-label", "Sync and Refresh");
		btn.style.cssText = "background:transparent;border:none;padding:6px;margin-right:4px;display:inline-flex;align-items:center;justify-content:center;border-radius:9999px;cursor:pointer;touch-action:manipulation;";
		btn.addEventListener("click", function (e) {
			e.preventDefault();
			e.stopPropagation();
			performFullSyncReload(false);
		});
		notifLink.parentElement.insertBefore(btn, notifLink);
		renderSyncButtonState();
	}

	function renderUpdatePill() {
		var pill = document.getElementById("aion-update-pill");
		if (!hasNewUpdates || isLoginRoute()) {
			if (pill) pill.style.display = "none";
			return;
		}
		if (!pill) {
			pill = document.createElement("button");
			pill.id = "aion-update-pill";
			pill.type = "button";
			pill.style.cssText = "position:fixed;top:62px;left:50%;transform:translateX(-50%);z-index:9990;padding:6px 14px;border-radius:9999px;background:#0f172a;color:#ffffff;font-size:12px;font-weight:600;border:none;box-shadow:0 8px 20px rgba(15,23,42,0.22);cursor:pointer;display:flex;align-items:center;gap:6px;";
			pill.innerHTML = '<span>↑ New updates · Tap to refresh</span>';
			pill.addEventListener("click", function () { performFullSyncReload(false); });
			document.body.appendChild(pill);
		}
		pill.style.display = "flex";
	}

	// Pull-to-Refresh handling Ionic Shadow DOM <ion-content>
	var ptrStartY = null;
	var ptrPullPx = 0;

	function isScrolledToTop(target) {
		if ((window.scrollY || window.pageYOffset || 0) > 1) return false;
		var ionContent = target && target.closest ? target.closest("ion-content") : getVisibleIonContent();
		if (ionContent && ionContent.shadowRoot) {
			var inner = ionContent.shadowRoot.querySelector(".inner-scroll, main");
			if (inner && inner.scrollTop > 1) return false;
		}
		var el = target;
		while (el && el !== document.body && el.nodeType === 1) {
			if (el.scrollTop && el.scrollTop > 1) return false;
			el = el.parentElement;
		}
		return true;
	}

	function getOrCreatePtrRing() {
		var ring = document.getElementById("aion-ptr-ring");
		if (!ring) {
			ring = document.createElement("div");
			ring.id = "aion-ptr-ring";
			ring.style.cssText = "position:fixed;top:12px;left:50%;transform:translate(-50%, -60px);z-index:100001;width:36px;height:36px;border-radius:9999px;background:#ffffff;border:1px solid #e2e8f0;box-shadow:0 4px 14px rgba(0,0,0,0.12);display:flex;align-items:center;justify-content:center;pointer-events:none;transition:transform 0.15s ease, opacity 0.15s ease;opacity:0;";
			ring.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#2563eb" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/></svg>';
			document.body.appendChild(ring);
		}
		return ring;
	}

	document.addEventListener("touchstart", function (e) {
		if (!e.touches || e.touches.length !== 1) { ptrStartY = null; return; }
		var t = e.target;
		if (!t || (t.closest && t.closest('dialog[open], [role="dialog"], ion-modal, iframe, .ion-overlay-wrapper, .gm-style, .leaflet-container, input, textarea, select, [contenteditable], #team-attendance-page-container, #compensatory-leave-page-container'))) {
			ptrStartY = null;
			return;
		}
		if (!isScrolledToTop(t)) {
			ptrStartY = null;
			return;
		}
		ptrStartY = e.touches[0].clientY;
		ptrPullPx = 0;
	}, { passive: true });

	document.addEventListener("touchmove", function (e) {
		if (ptrStartY === null || !e.touches || e.touches.length !== 1) return;
		var delta = e.touches[0].clientY - ptrStartY;
		if (delta <= 8) return;
		ptrPullPx = Math.min(delta * 0.55, 86);
		var ring = getOrCreatePtrRing();
		ring.style.opacity = String(Math.min(ptrPullPx / 50, 1));
		ring.style.transform = "translate(-50%, " + (ptrPullPx - 30) + "px) rotate(" + (ptrPullPx * 3) + "deg)";
	}, { passive: true });

	document.addEventListener("touchend", function () {
		if (ptrStartY === null) return;
		var ring = document.getElementById("aion-ptr-ring");
		if (ring) {
			ring.style.opacity = "0";
			ring.style.transform = "translate(-50%, -60px)";
		}
		if (ptrPullPx >= 64) {
			performFullSyncReload(false);
		}
		ptrStartY = null;
		ptrPullPx = 0;
	}, { passive: true });

	// Write-only Fetch Watcher (ignores pwa_sync / team_attendance / reads)
	var origFetch = window.fetch;
	var writeSyncTimer = null;
	var checkinReconcileTimer = null;
	if (typeof origFetch === "function") {
		window.fetch = function (input, init) {
			var url = typeof input === "string" ? input : (input && input.url) || "";
			var method = (init && init.method ? String(init.method) : "GET").toUpperCase();
			var reqBody = init && init.body ? String(init.body) : "";
			return origFetch.apply(this, arguments).then(function (resp) {
				if (resp && resp.ok && method !== "GET") {
					var isWriteApi = /\/(frappe\.client\.(save|submit|insert|cancel|delete)|frappe\.model\.workflow\.apply_workflow|hrms\.api\.(add_log_based_on_employee_field)|hrms_custom\.api\.(leave_application\.cancel_pending_leave|pwa_sync\.action_team_request|compensatory_leave\.(approve|reject|submit|cancel).*))/.test(url);
					if (isWriteApi && url.indexOf("get_") === -1) {
						var isCheckinInsert = url.indexOf("frappe.client.insert") !== -1 && reqBody.indexOf("Employee Checkin") !== -1;
						if (writeSyncTimer) clearTimeout(writeSyncTimer);
						writeSyncTimer = setTimeout(function () { checkSyncStamp(true); }, isCheckinInsert ? 150 : 1400);
						if (isCheckinInsert) {
							checkinHistoryLoadedOnce = false;
							if (checkinReconcileTimer) clearTimeout(checkinReconcileTimer);
							checkinReconcileTimer = setTimeout(function () {
								if (!isHomeRoute() || isSyncing) return;
								var nativeBtn = document.getElementById("open-checkin-modal");
								var sum = latestSummary && latestSummary.home_checkin_summary;
								if (nativeBtn && sum && sum.last_log_type) {
									var nativeIsIn = (nativeBtn.textContent || "").indexOf("Check Out") !== -1;
									var serverIsIn = sum.last_log_type === "IN";
									if (nativeIsIn !== serverIsIn) {
										performFullSyncReload(false);
									}
								}
							}, 1600);
						}
					}
				}
				if (resp && resp.ok && (
					url.indexOf("hrms.api.get_leave_applications") !== -1 ||
					(url.indexOf("frappe.client.get_list") !== -1 && reqBody.indexOf("Leave Application") !== -1)
				)) {
					resp.clone().json().then(function (data) {
						if (data && Array.isArray(data.message)) {
							ingestLeaveApplications(data.message);
						}
					}).catch(function () { });
				}
				return resp;
			});
		};
	}

	// =========================================================================
	// 4. HOME CHECK-IN CARD & QUICK LINKS POLISH
	// =========================================================================
	function formatCheckinSummaryTime(rawTime) {
		if (!rawTime) return "";
		var m = String(rawTime).match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
		if (!m) return String(rawTime);
		var hr = parseInt(m[4], 10);
		var ap = hr >= 12 ? "pm" : "am";
		var hr12 = hr % 12;
		if (hr12 === 0) hr12 = 12;
		var hh = ("0" + hr12).slice(-2);
		var timeOnly = hh + ":" + m[5] + " " + ap;
		var now = new Date();
		var todayYmd = now.getFullYear() + "-" + ("0" + (now.getMonth() + 1)).slice(-2) + "-" + ("0" + now.getDate()).slice(-2);
		if ((m[1] + "-" + m[2] + "-" + m[3]) === todayYmd) return timeOnly;
		var months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
		var monName = months[parseInt(m[2], 10) - 1] || m[2];
		return timeOnly + " on " + parseInt(m[3], 10) + " " + monName;
	}

	function syncHomeCheckinCard() {
		if (!isHomeRoute()) return;
		var nativeBtn = document.getElementById("open-checkin-modal");
		if (!nativeBtn) return;

		var nativeCard = nativeBtn.closest(".bg-white") || nativeBtn.parentElement;
		if (!nativeCard || !nativeCard.parentElement) return;

		// Hide native CheckIn box cleanly (never remove from DOM so Vue vnode & GATE_JS keep working)
		if (nativeCard.getAttribute("data-aion-hidden-native") !== "1") {
			nativeCard.setAttribute("data-aion-hidden-native", "1");
			nativeCard.style.display = "none";
		}

		var sibling = nativeCard.parentElement.querySelector("[data-pwa-enhanced='checkin']");
		if (!sibling) {
			sibling = document.createElement("div");
			sibling.setAttribute("data-pwa-enhanced", "checkin");
			sibling.style.cssText = "width:100%;background:#ffffff;border-radius:16px;border:1px solid #e2e8f0;overflow:hidden;box-shadow:0 1px 3px rgba(15,23,42,0.04);margin-bottom:4px;";
			nativeCard.parentElement.insertBefore(sibling, nativeCard);
		}

		// Prefer latestSummary.home_checkin_summary so stale Vue Socket.IO state never hides a check-in/out
		var h2 = nativeCard.querySelector("h2");
		var greeting = (h2 && h2.textContent) ? h2.textContent.replace("👋", "").trim() : "Welcome";
		var btnText = (nativeBtn.textContent || "").trim();
		var sum = latestSummary && latestSummary.home_checkin_summary;
		var isCheckedIn = (sum && sum.last_log_type)
			? (sum.last_log_type === "IN")
			: (btnText.indexOf("Check Out") !== -1);
		var statusSubEl = nativeCard.querySelector(".text-gray-500");
		var rawSubText = statusSubEl ? statusSubEl.textContent : "";
		var timeMatch = rawSubText.match(/at\s+([^·]+)/i);
		var timeVal = (sum && sum.last_log_time)
			? formatCheckinSummaryTime(sum.last_log_time)
			: (timeMatch ? timeMatch[1].trim() : "—");
		var locVal = sum
			? (sum.location || "Assigned Location")
			: "—";

		var headerBg = isCheckedIn
			? "linear-gradient(180deg, #ecfdf5 0%, #ffffff 100%)"
			: "linear-gradient(180deg, #eff6ff 0%, #ffffff 100%)";
		var borderAccent = isCheckedIn ? "#a7f3d0" : "#bfdbfe";
		var pillStyle = isCheckedIn
			? "background:#ecfdf5;border:1px solid #a7f3d0;color:#047857;"
			: "background:#eff6ff;border:1px solid #bfdbfe;color:#1d4ed8;";
		var pingDot = isCheckedIn ? "#10b981" : "#2563eb";
		var pillText = isCheckedIn ? "Checked In" : "Ready to Check In";
		var leftLabel = isCheckedIn ? "Checked In At" : "Last Check-Out";
		var ctaBg = isCheckedIn ? "#111827" : "#2563eb";
		var ctaLabel = isCheckedIn ? "Check Out" : "Check In";

		var todayDisp = new Date().toLocaleDateString("en-US", { weekday: "short", day: "numeric", month: "short" });
		var stateKey = [greeting, isCheckedIn, timeVal, locVal].join("|");
		if (sibling.getAttribute("data-state-key") === stateKey) return;
		sibling.setAttribute("data-state-key", stateKey);
		sibling.style.borderColor = borderAccent;

		sibling.innerHTML = [
			'<div style="padding:14px 16px 10px 16px;background:' + headerBg + ';display:flex;align-items:flex-start;justify-content:space-between;gap:8px;border-bottom:1px solid #f1f5f9;">',
			'  <div>',
			'    <div style="font-size:11px;font-weight:500;color:#64748b;">' + escapeHtml(todayDisp) + '</div>',
			'    <div style="font-size:17px;font-weight:700;color:#0f172a;margin-top:2px;">' + escapeHtml(greeting) + '</div>',
			'  </div>',
			'  <span style="display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:9999px;font-size:11px;font-weight:600;white-space:nowrap;' + pillStyle + '">',
			'    <span class="aion-live-dot" style="width:7px;height:7px;border-radius:9999px;background:' + pingDot + ';"></span>',
			'    <span>' + pillText + '</span>',
			'  </span>',
			'</div>',
			'<div style="padding:12px 16px 16px 16px;display:flex;flex-direction:column;gap:12px;">',
			'  <div style="display:grid;grid-template-columns:1fr 1fr;padding:10px 8px;border-radius:12px;background:#f8fafc;border:1px solid #e2e8f0;text-align:center;">',
			'    <div style="border-right:1px solid #e2e8f0;padding-right:6px;">',
			'      <div style="font-size:10px;color:#64748b;font-weight:500;">' + leftLabel + '</div>',
			'      <div style="font-size:12px;font-weight:600;color:#0f172a;margin-top:2px;">' + escapeHtml(timeVal) + '</div>',
			'    </div>',
			'    <div style="padding-left:6px;min-width:0;">',
			'      <div style="font-size:10px;color:#64748b;font-weight:500;">Location</div>',
			'      <div style="font-size:12px;font-weight:600;color:#0f172a;margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + escapeHtml(locVal) + '</div>',
			'    </div>',
			'  </div>',
			'  <div style="display:flex;align-items:center;gap:8px;">',
			'    <button type="button" data-aion-trigger-checkin="1" class="aion-tap" style="flex:1;padding:11px 14px;border-radius:12px;border:none;background:' + ctaBg + ';color:#ffffff;font-size:14px;font-weight:600;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:6px;">',
			'      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>',
			'      <span>' + ctaLabel + '</span>',
			'    </button>',
			'    <button type="button" data-aion-trigger-list="1" class="aion-tap" style="padding:11px 12px;border-radius:12px;border:1px solid #e2e8f0;background:#ffffff;color:#334155;font-size:12px;font-weight:600;cursor:pointer;white-space:nowrap;">View List</button>',
			'  </div>',
			'</div>',
		].join("\n");

		sibling.querySelector("[data-aion-trigger-checkin]").onclick = function () {
			var curSum = latestSummary && latestSummary.home_checkin_summary;
			if (curSum && curSum.last_log_type) {
				var nativeIsIn = ((nativeBtn.textContent || "").indexOf("Check Out") !== -1);
				var serverIsIn = curSum.last_log_type === "IN";
				if (nativeIsIn !== serverIsIn) {
					performFullSyncReload(false);
					return;
				}
			}
			nativeBtn.click();
		};
		sibling.querySelector("[data-aion-trigger-list]").onclick = function () {
			var viewLink = nativeCard.querySelector("span.underline, a[href*='employee-checkins']");
			if (viewLink) viewLink.click();
		};
	}

	function polishQuickLinks() {
		if (!isHomeRoute()) return;
		var links = document.querySelectorAll('a[href*="/hrms/"]');
		links.forEach(function (a) {
			if (a.getAttribute("data-aion-ql") === "1") return;
			var href = a.getAttribute("href") || "";
			var cls = "";
			var svgMarkup = "";
			if (href.indexOf("attendance-requests") !== -1) {
				cls = "aion-ql-emerald";
				svgMarkup = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>';
			} else if (href.indexOf("leave-applications") !== -1) {
				cls = "aion-ql-indigo";
				svgMarkup = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>';
			} else if (href.indexOf("salary-slips") !== -1) {
				cls = "aion-ql-slate";
				svgMarkup = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>';
			} else {
				return;
			}
			var svg = a.querySelector("svg");
			if (svg && !svg.parentElement.classList.contains("aion-ql-icon")) {
				a.setAttribute("data-aion-ql", "1");
				var wrap = document.createElement("span");
				wrap.className = "aion-ql-icon " + cls;
				wrap.innerHTML = svgMarkup;
				svg.parentElement.replaceChild(wrap, svg);
			}
		});
	}

	// =========================================================================
	// 5. TEAM REQUESTS POWER UPGRADE (Badge, Filters, Balance Pill, 1-Tap Approve/Reject)
	// =========================================================================
	function findTeamRequestsTabButton() {
		var btns = document.querySelectorAll("button, [role='tab']");
		for (var i = 0; i < btns.length; i++) {
			var t = (btns[i].textContent || "").trim();
			if (t.indexOf("Team Requests") === 0 && !btns[i].closest("[data-pwa-team-requests]")) {
				return btns[i];
			}
		}
		return null;
	}

	function updateTeamRequestsBadge(count) {
		var btn = findTeamRequestsTabButton();
		if (!btn) return;
		btn.style.display = "inline-flex";
		btn.style.alignItems = "center";
		btn.style.justifyContent = "center";
		btn.style.gap = "6px";

		var badge = btn.querySelector("#aion-team-req-badge");
		if (count <= 0) {
			if (badge) badge.style.display = "none";
			return;
		}
		if (!badge) {
			badge = document.createElement("span");
			badge.id = "aion-team-req-badge";
			badge.style.cssText = "display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 5px;border-radius:9999px;background:#dc2626;color:#ffffff;font-size:10px;font-weight:700;line-height:1;";
			btn.appendChild(badge);
		}
		badge.style.display = "inline-flex";
		badge.textContent = String(count);
	}

	function loadTeamRequestsData() {
		teamReqLoading = true;
		renderTeamRequestsPanel();

		fetch("/api/method/hrms_custom.api.pwa_sync.get_team_requests_unified", {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-Frappe-CSRF-Token": getCsrf(),
			},
			body: JSON.stringify({
				request_type: teamReqTypeFilter === "All" ? null : teamReqTypeFilter,
				status_filter: teamReqStatusFilter,
				sort_order: teamReqSort,
				search: teamReqSearch || null,
				limit: 40,
			}),
		})
			.then(function (r) { return r.json(); })
			.then(function (res) {
				teamReqLoading = false;
				teamReqData = (res && res.message) || { items: [], pending_count: 0, filter_options: {} };
				updateTeamRequestsBadge(teamReqData.pending_count || 0);
				renderTeamRequestsPanel();
			})
			.catch(function () {
				teamReqLoading = false;
				renderTeamRequestsPanel();
			});
	}

	function openRejectReasonDialog(onConfirm) {
		var dlg = document.getElementById("aion-reject-reason-dialog");
		if (!dlg) {
			dlg = document.createElement("dialog");
			dlg.id = "aion-reject-reason-dialog";
			dlg.setAttribute("closedby", "any");
			dlg.className = "aion-dialog";
			dlg.style.cssText = "padding:0;border:none;border-radius:16px;max-width:360px;width:92%;background:#ffffff;box-shadow:0 20px 40px rgba(0,0,0,0.2);overscroll-behavior:contain;";
			document.body.appendChild(dlg);
		}
		dlg.innerHTML = [
			'<form method="dialog" style="padding:18px;display:flex;flex-direction:column;gap:12px;">',
			'  <div style="font-size:15px;font-weight:700;color:#0f172a;">Reject Request</div>',
			'  <textarea id="aion-reject-txt" rows="3" placeholder="Optional rejection reason..." style="width:100%;padding:10px;border-radius:10px;border:1px solid #cbd5e1;font-size:13px;outline:none;box-sizing:border-box;"></textarea>',
			'  <div style="display:flex;justify-content:flex-end;gap:8px;">',
			'    <button type="button" id="aion-rej-cancel" style="padding:8px 14px;border-radius:8px;border:1px solid #e2e8f0;background:#ffffff;color:#475569;font-size:12px;font-weight:600;cursor:pointer;">Cancel</button>',
			'    <button type="button" id="aion-rej-confirm" style="padding:8px 14px;border-radius:8px;border:none;background:#dc2626;color:#ffffff;font-size:12px;font-weight:600;cursor:pointer;">Confirm Reject</button>',
			'  </div>',
			'</form>',
		].join("\n");
		try { if (!dlg.open) dlg.showModal(); } catch (e) { dlg.setAttribute("open", "true"); }
		dlg.querySelector("#aion-rej-cancel").onclick = function () { dlg.close(); };
		dlg.querySelector("#aion-rej-confirm").onclick = function () {
			var txt = (dlg.querySelector("#aion-reject-txt").value || "").trim();
			dlg.close();
			onConfirm(txt);
		};
	}

	function renderTeamRequestsPanel() {
		var tabBtn = findTeamRequestsTabButton();
		if (!tabBtn) return;

		var isTeamActive = tabBtn.getAttribute("aria-selected") === "true" ||
			(tabBtn.className || "").indexOf("bg-white") !== -1 ||
			(tabBtn.className || "").indexOf("shadow") !== -1;

		// Locate RequestPanel root right above or next to the tablist
		var tabList = tabBtn.parentElement;
		var panelWrap = tabList && tabList.parentElement;
		if (!panelWrap) return;

		var stockListBox = null;
		for (var i = 0; i < panelWrap.children.length; i++) {
			var ch = panelWrap.children[i];
			if (ch !== tabList && !ch.hasAttribute("data-pwa-team-requests")) {
				stockListBox = ch;
				break;
			}
		}

		var customBox = panelWrap.querySelector("[data-pwa-team-requests='1']");
		if (!isTeamActive) {
			if (customBox) customBox.style.display = "none";
			if (stockListBox) stockListBox.style.display = "";
			return;
		}

		if (stockListBox) stockListBox.style.display = "none";
		if (!customBox) {
			customBox = document.createElement("div");
			customBox.setAttribute("data-pwa-team-requests", "1");
			customBox.style.cssText = "display:flex;flex-direction:column;gap:10px;padding-top:10px;padding-bottom:84px;";
			panelWrap.appendChild(customBox);

			customBox.addEventListener("change", function (e) {
				if (e.target.id === "aion-tr-type") { teamReqTypeFilter = e.target.value; loadTeamRequestsData(); }
				else if (e.target.id === "aion-tr-status") { teamReqStatusFilter = e.target.value; loadTeamRequestsData(); }
				else if (e.target.id === "aion-tr-sort") { teamReqSort = e.target.value; loadTeamRequestsData(); }
			});

			customBox.addEventListener("input", function (e) {
				if (e.target && e.target.id === "aion-tr-search") {
					var val = e.target.value || "";
					var clr = customBox.querySelector("#aion-tr-search-clear");
					if (clr) clr.style.display = val.trim() ? "flex" : "none";
					if (teamReqSearchTimer) clearTimeout(teamReqSearchTimer);
					teamReqSearchTimer = setTimeout(function () {
						var nextQ = val.trim();
						if (nextQ !== teamReqSearch) {
							teamReqSearch = nextQ;
							loadTeamRequestsData();
						}
					}, 250);
				}
			});

			customBox.addEventListener("click", function (e) {
				var clrBtn = e.target.closest("#aion-tr-search-clear");
				if (clrBtn) {
					e.preventDefault(); e.stopPropagation();
					var inp = customBox.querySelector("#aion-tr-search");
					if (inp) { inp.value = ""; inp.focus(); }
					clrBtn.style.display = "none";
					if (teamReqSearchTimer) clearTimeout(teamReqSearchTimer);
					if (teamReqSearch !== "") {
						teamReqSearch = "";
						loadTeamRequestsData();
					}
					return;
				}
				var appBtn = e.target.closest("[data-aion-tr-approve]");
				var rejBtn = e.target.closest("[data-aion-tr-reject]");
				if (!appBtn && !rejBtn) return;
				e.preventDefault(); e.stopPropagation();

				var el = appBtn || rejBtn;
				var dt = el.getAttribute("data-dt");
				var dn = el.getAttribute("data-dn");
				var mod = el.getAttribute("data-mod");
				var act = appBtn ? "Approve" : "Reject";

				var extractServerMsg = function (d, fallback) {
					try {
						if (d && d._server_messages) {
							var arr = JSON.parse(d._server_messages);
							if (Array.isArray(arr) && arr.length) {
								var item = JSON.parse(arr[0]);
								if (item && item.message) {
									var tmp = document.createElement("div");
									tmp.innerHTML = item.message;
									var txt = (tmp.textContent || tmp.innerText || "").trim();
									if (txt) return txt;
								}
							}
						}
						if (d && d.exception) {
							var parts = String(d.exception).split(": ");
							var msg = parts.length > 1 ? parts.slice(1).join(": ").trim() : String(d.exception).trim();
							if (msg) return msg;
						}
					} catch (e) {}
					return fallback || "Action failed";
				};

				var runAction = function (reasonText) {
					el.disabled = true;
					el.textContent = act === "Approve" ? "Approving..." : "Rejecting...";
					fetch("/api/method/hrms_custom.api.pwa_sync.action_team_request", {
						method: "POST",
						headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": getCsrf() },
						body: JSON.stringify({ doctype: dt, docname: dn, action: act, reason: reasonText || null, expected_modified: mod }),
					})
						.then(function (r) {
							return r.json().then(function (d) {
								if (!r.ok || d.exc) throw new Error(extractServerMsg(d, "Action failed"));
								return d;
							});
						})
						.then(function () {
							loadTeamRequestsData();
							checkSyncStamp(true);
						})
						.catch(function (err) {
							el.disabled = false;
							el.textContent = act;
							showPwaToast(err.message || "Could not process request.", true);
						});
				};

				if (act === "Reject") {
					openRejectReasonDialog(runAction);
				} else {
					runAction("");
				}
			});
		}
		customBox.style.display = "flex";

		if (!teamReqData && !teamReqLoading) {
			loadTeamRequestsData();
			return;
		}

		var opts = (teamReqData && teamReqData.filter_options) || {};
		var leaveTypes = opts.leave_types || [];
		var attReasons = opts.attendance_reasons || [];
		var items = (teamReqData && teamReqData.items) || [];

		var renderKey = [
			teamReqLoading ? "1" : "0",
			teamReqTypeFilter,
			teamReqStatusFilter,
			teamReqSort,
			teamReqSearch,
			leaveTypes.length,
			attReasons.length,
			items.map(function (x) { return x.name + "@" + x.modified + "@" + x.status; }).join(","),
		].join("|");
		if (customBox.getAttribute("data-tr-key") === renderKey) return;
		customBox.setAttribute("data-tr-key", renderKey);

		var typeOptionsHtml = ['<option value="All">All Request Types</option>'];
		if (leaveTypes.length) {
			typeOptionsHtml.push('<optgroup label="Leave Types">' + leaveTypes.map(function (lt) {
				return '<option value="' + escapeHtml(lt) + '"' + (teamReqTypeFilter === lt ? " selected" : "") + '>' + escapeHtml(lt) + '</option>';
			}).join("") + '</optgroup>');
		}
		if (attReasons.length) {
			typeOptionsHtml.push('<optgroup label="Attendance Requests">' + attReasons.map(function (ar) {
				return '<option value="' + escapeHtml(ar) + '"' + (teamReqTypeFilter === ar ? " selected" : "") + '>' + escapeHtml(ar) + '</option>';
			}).join("") + '<option value="Comp-Off Credit"' + (teamReqTypeFilter === "Comp-Off Credit" ? " selected" : "") + '>Comp-Off Credit</option></optgroup>');
		}

		var cardsHtml = "";
		if (teamReqLoading) {
			cardsHtml = '<div class="aion-skeleton" style="height:82px;border-radius:12px;"></div><div class="aion-skeleton" style="height:82px;border-radius:12px;"></div>';
		} else if (!items.length) {
			cardsHtml = '<div style="padding:24px 14px;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;text-align:center;font-size:12px;color:#64748b;">No matching requests found.</div>';
		} else {
			cardsHtml = items.map(function (it) {
				var balPill = "";
				if (it.doctype === "Leave Application" && it.is_pending && it.leave_balance !== null && it.leave_balance !== undefined) {
					var balStyle = it.insufficient_balance
						? "background:#fff1f2;border:1px solid #fecdd3;color:#be123c;"
						: "background:#ecfdf5;border:1px solid #a7f3d0;color:#047857;";
					var shortVal = Math.max(0, (it.total_days || 0) - it.leave_balance);
					var balLabel = it.insufficient_balance
						? ("Bal: " + it.leave_balance + "d · Short " + shortVal.toFixed(1) + "d")
						: ("Bal: " + it.leave_balance + "d");
					balPill = '<span style="padding:2px 7px;border-radius:6px;font-size:10px;font-weight:600;' + balStyle + '">' + escapeHtml(balLabel) + '</span>';
				}
				var statusCol = it.status === "Approved"
					? "background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;"
					: (it.status === "Rejected"
						? "background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;"
						: "background:#fffbeb;color:#92400e;border:1px solid #fde68a;");

				var actionBtns = it.is_pending ? [
					'<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;padding-top:4px;">',
					'  <button type="button" data-aion-tr-reject="1" data-dt="' + escapeHtml(it.doctype) + '" data-dn="' + escapeHtml(it.name) + '" data-mod="' + escapeHtml(it.modified) + '" class="aion-tap" style="padding:7px 10px;border-radius:9px;border:1px solid #fecaca;background:#ffffff;color:#dc2626;font-size:12px;font-weight:600;cursor:pointer;">Reject</button>',
					'  <button type="button" data-aion-tr-approve="1" data-dt="' + escapeHtml(it.doctype) + '" data-dn="' + escapeHtml(it.name) + '" data-mod="' + escapeHtml(it.modified) + '" class="aion-tap" style="padding:7px 10px;border-radius:9px;border:none;background:#059669;color:#ffffff;font-size:12px;font-weight:600;cursor:pointer;">Approve</button>',
					'</div>',
				].join("\n") : "";

				var appliedOnHtml = it.applied_on_label
					? ('<div style="font-size:11px;color:#64748b;margin-top:2px;">Applied on: <span style="font-weight:600;color:#475569;">' + escapeHtml(it.applied_on_label) + '</span></div>')
					: "";
				var attDetailsHtml = "";
				if (it.doctype === "Attendance Request" && (it.punch_summary || (it.has_time_coverage && it.applied_time_label))) {
					var detLines = [];
					if (it.punch_summary) {
						detLines.push('<div style="color:#334155;"><span style="color:#64748b;font-weight:600;">Punches:</span> ' + escapeHtml(it.punch_summary) + '</div>');
					}
					if (it.has_time_coverage && it.applied_time_label) {
						detLines.push('<div style="color:#1d4ed8;"><span style="color:#64748b;font-weight:600;">Applied Time:</span> ' + escapeHtml(it.applied_time_label) + '</div>');
					}
					attDetailsHtml = '<div style="padding:7px 9px;border-radius:8px;background:#f8fafc;border:1px solid #e2e8f0;font-size:11px;display:flex;flex-direction:column;gap:3px;">' + detLines.join("") + '</div>';
				}

				return [
					'<div style="padding:12px;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;display:flex;flex-direction:column;gap:8px;">',
					'  <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px;">',
					'    <div style="min-width:0;">',
					'      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">',
					'        <span style="font-size:13px;font-weight:700;color:#0f172a;">' + escapeHtml(it.request_type) + '</span>',
					balPill,
					'      </div>',
					'      <div style="font-size:12px;color:#475569;margin-top:2px;">' + escapeHtml(it.employee_name) + ' · ' + escapeHtml(it.sub_label) + '</div>',
					appliedOnHtml,
					'      <div style="font-size:11px;color:#475569;margin-top:4px;line-height:1.35;white-space:normal;word-break:break-word;"><span style="color:#64748b;font-weight:600;">Reason:</span> ' + escapeHtml((it.reason_text && it.reason_text.trim()) ? it.reason_text.trim() : "—") + '</div>',
					'    </div>',
					'    <span style="padding:2px 8px;border-radius:9999px;font-size:10px;font-weight:600;white-space:nowrap;flex-shrink:0;' + statusCol + '">' + escapeHtml(it.status) + '</span>',
					'  </div>',
					attDetailsHtml,
					actionBtns,
					'</div>',
				].join("\n");
			}).join("\n");
		}

		var controlsEl = customBox.querySelector("#aion-tr-controls");
		var cardsEl = customBox.querySelector("#aion-tr-cards");
		if (!controlsEl || !cardsEl) {
			customBox.innerHTML = [
				'<div id="aion-tr-controls" style="display:flex;flex-direction:column;gap:6px;">',
				'  <div style="position:relative;display:flex;align-items:center;">',
				'    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#94a3b8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="position:absolute;left:10px;pointer-events:none;"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>',
				'    <input id="aion-tr-search" type="search" value="' + escapeHtml(teamReqSearch) + '" placeholder="Search employee name or code..." autocomplete="off" style="width:100%;padding:8px 30px 8px 30px;border-radius:9px;border:1px solid #cbd5e1;background:#ffffff;font-size:12px;color:#0f172a;outline:none;box-sizing:border-box;" />',
				'    <button id="aion-tr-search-clear" type="button" aria-label="Clear search" style="position:absolute;right:6px;width:22px;height:22px;border-radius:9999px;border:none;background:#f1f5f9;color:#475569;font-size:13px;line-height:1;display:' + (teamReqSearch ? "flex" : "none") + ';align-items:center;justify-content:center;cursor:pointer;">×</button>',
				'  </div>',
				'  <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;">',
				'    <select id="aion-tr-type" class="aion-select" style="grid-column:span 2;padding:7px 10px;border-radius:9px;border:1px solid #cbd5e1;background-color:#ffffff;font-size:12px;color:#0f172a;">' + typeOptionsHtml.join("") + '</select>',
				'    <select id="aion-tr-status" class="aion-select" style="padding:7px 10px;border-radius:9px;border:1px solid #cbd5e1;background-color:#ffffff;font-size:12px;color:#0f172a;">',
				'      <option value="Pending"' + (teamReqStatusFilter === "Pending" ? " selected" : "") + '>Pending / Open</option>',
				'      <option value="Approved"' + (teamReqStatusFilter === "Approved" ? " selected" : "") + '>Approved</option>',
				'      <option value="Rejected"' + (teamReqStatusFilter === "Rejected" ? " selected" : "") + '>Rejected</option>',
				'      <option value="All"' + (teamReqStatusFilter === "All" ? " selected" : "") + '>All Status</option>',
				'    </select>',
				'    <select id="aion-tr-sort" class="aion-select" style="padding:7px 10px;border-radius:9px;border:1px solid #cbd5e1;background-color:#ffffff;font-size:12px;color:#0f172a;">',
				'      <option value="newest"' + (teamReqSort === "newest" ? " selected" : "") + '>Newest First</option>',
				'      <option value="oldest"' + (teamReqSort === "oldest" ? " selected" : "") + '>Oldest First</option>',
				'    </select>',
				'  </div>',
				'</div>',
				'<div id="aion-tr-cards" style="display:flex;flex-direction:column;gap:10px;"></div>',
			].join("\n");
			cardsEl = customBox.querySelector("#aion-tr-cards");
		} else {
			var typeSel = controlsEl.querySelector("#aion-tr-type");
			if (typeSel) {
				var optKey = leaveTypes.length + "|" + attReasons.length;
				if (typeSel.getAttribute("data-opt-key") !== optKey) {
					typeSel.setAttribute("data-opt-key", optKey);
					typeSel.innerHTML = typeOptionsHtml.join("");
				}
				typeSel.value = teamReqTypeFilter;
			}
		}
		if (cardsEl) cardsEl.innerHTML = cardsHtml;
	}

	// =========================================================================
	// 5B. DATE-WISE GROUPED EMPLOYEE CHECK-IN HISTORY (/hrms/employee-checkins)
	// =========================================================================
	function loadCheckinHistoryGrouped(append) {
		if (checkinHistoryLoading) return;
		checkinHistoryLoading = true;
		var offset = append ? checkinHistoryDays.length : 0;
		if (!append) checkinHistoryLoadedOnce = true;
		renderCheckinHistoryGrouped();

		fetch("/api/method/hrms_custom.api.pwa_sync.get_my_checkin_history_grouped", {
			method: "POST",
			headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": getCsrf() },
			body: JSON.stringify({ limit_days: 30, offset_days: offset }),
		})
			.then(function (r) { return r.ok ? r.json() : null; })
			.then(function (res) {
				checkinHistoryLoading = false;
				var msg = (res && res.message) || {};
				var newDays = Array.isArray(msg.days) ? msg.days : [];
				checkinHistoryDays = append ? checkinHistoryDays.concat(newDays) : newDays;
				checkinHistoryHasMore = Boolean(msg.has_more);
				renderCheckinHistoryGrouped();
			})
			.catch(function () {
				checkinHistoryLoading = false;
				renderCheckinHistoryGrouped();
			});
	}

	function renderCheckinHistoryGrouped() {
		var filterBtn = document.getElementById("show-filter-modal");
		if (!isCheckinHistoryRoute()) {
			if (filterBtn) filterBtn.style.display = "";
			return;
		}
		if (filterBtn) filterBtn.style.display = "none";

		var ion = getVisibleIonContent("Employee Checkin History") || getVisibleIonContent();
		if (!ion) return;
		var wrap = ion.querySelector(".w-full");
		if (!wrap || !wrap.parentElement) return;

		for (var i = 0; i < wrap.children.length; i++) {
			var ch = wrap.children[i];
			if (!ch.hasAttribute("data-pwa-checkin-history")) {
				ch.style.display = "none";
			}
		}

		var host = wrap.querySelector("[data-pwa-checkin-history='1']");
		if (!host) {
			host = document.createElement("div");
			host.setAttribute("data-pwa-checkin-history", "1");
			host.style.cssText = "display:flex;flex-direction:column;gap:10px;padding:12px 14px 84px 14px;width:100%;box-sizing:border-box;";
			wrap.appendChild(host);

			host.addEventListener("click", function (e) {
				var moreBtn = e.target.closest("#aion-ck-load-more");
				if (moreBtn) {
					e.preventDefault();
					loadCheckinHistoryGrouped(true);
					return;
				}
				var dayHdr = e.target.closest("[data-aion-ck-date]");
				if (dayHdr) {
					e.preventDefault();
					openAttendanceDayDialog(dayHdr.getAttribute("data-aion-ck-date"));
				}
			});
		}

		if (!checkinHistoryLoadedOnce && !checkinHistoryLoading) {
			loadCheckinHistoryGrouped(false);
			return;
		}

		var renderKey = [
			checkinHistoryLoading ? "1" : "0",
			checkinHistoryHasMore ? "1" : "0",
			checkinHistoryDays.map(function (d) { return d.date + ":" + d.punch_count; }).join(","),
		].join("|");
		if (host.getAttribute("data-ck-key") === renderKey) return;
		host.setAttribute("data-ck-key", renderKey);

		if (checkinHistoryLoading && !checkinHistoryDays.length) {
			host.innerHTML = '<div class="aion-skeleton" style="height:94px;border-radius:14px;"></div><div class="aion-skeleton" style="height:94px;border-radius:14px;"></div>';
			return;
		}

		if (!checkinHistoryDays.length) {
			host.innerHTML = '<div style="padding:28px 16px;background:#ffffff;border:1px solid #e2e8f0;border-radius:14px;text-align:center;font-size:13px;color:#64748b;">No check-in history found.</div>';
			return;
		}

		var cardsHtml = checkinHistoryDays.map(function (day) {
			var punchRows = (day.punches || []).map(function (p, idx) {
				var isIn = p.log_type === "IN";
				var pillStyle = isIn
					? "background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;"
					: "background:#f1f5f9;color:#334155;border:1px solid #cbd5e1;";
				var autoTag = p.custom_auto_closed
					? '<span style="margin-left:5px;padding:1px 5px;border-radius:4px;font-size:9px;font-weight:700;background:#fffbeb;color:#b45309;border:1px solid #fde68a;">Auto</span>'
					: "";
				var borderTop = idx > 0 ? "border-top:1px solid #f1f5f9;" : "";
				return [
					'<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 0;' + borderTop + '">',
					'  <div style="display:flex;align-items:center;gap:8px;min-width:0;">',
					'    <span style="min-width:34px;text-align:center;padding:2px 6px;border-radius:6px;font-size:10px;font-weight:700;' + pillStyle + '">' + escapeHtml(p.log_type) + '</span>',
					'    <span style="font-size:13px;font-weight:600;color:#0f172a;white-space:nowrap;">' + escapeHtml(p.time_str) + '</span>',
					autoTag,
					'  </div>',
					'  <span style="font-size:11px;color:#64748b;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:48%;text-align:right;">' + escapeHtml(p.location || "—") + '</span>',
					'</div>',
				].join("\n");
			}).join("\n");

			return [
				'<div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:14px;overflow:hidden;box-shadow:0 1px 2px rgba(15,23,42,0.03);">',
				'  <button type="button" data-aion-ck-date="' + escapeHtml(day.date) + '" style="width:100%;padding:10px 14px;background:#f8fafc;border:none;border-bottom:1px solid #e2e8f0;display:flex;align-items:center;justify-content:space-between;gap:8px;cursor:pointer;text-align:left;">',
				'    <span style="font-size:13px;font-weight:700;color:#0f172a;">' + escapeHtml(day.date_label) + '</span>',
				'    <span style="font-size:11px;font-weight:600;color:#475569;">' + day.punch_count + ' ' + (day.punch_count === 1 ? "punch" : "punches") + ' · ' + escapeHtml(day.span_label || "—") + ' ›</span>',
				'  </button>',
				'  <div style="padding:2px 14px;">' + punchRows + '</div>',
				'</div>',
			].join("\n");
		}).join("\n");

		var moreHtml = checkinHistoryHasMore
			? '<button id="aion-ck-load-more" type="button" style="width:100%;padding:10px;border-radius:10px;border:1px solid #cbd5e1;background:#ffffff;color:#0f172a;font-size:12px;font-weight:600;cursor:pointer;">' + (checkinHistoryLoading ? "Loading..." : "Load More Days") + '</button>'
			: "";

		host.innerHTML = cardsHtml + moreHtml;
	}

	// =========================================================================
	// 6. ATTENDANCE 26TH-25TH CALENDAR, 2x3 LEGENDS, CYCLE SUMMARY & DATE POPUP
	// =========================================================================
	function loadAttendanceCycleSummary(refDate) {
		if (refDate !== undefined) attCycleRefDate = refDate;
		attCycleLoading = true;
		renderAttendanceEnhancement();

		fetch("/api/method/hrms_custom.api.pwa_sync.get_my_attendance_cycle_summary", {
			method: "POST",
			headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": getCsrf() },
			body: JSON.stringify({ ref_date: attCycleRefDate }),
		})
			.then(function (r) { return r.json(); })
			.then(function (res) {
				attCycleLoading = false;
				if (res && res.message) {
					attCycleData = res.message;
				}
				renderAttendanceEnhancement();
			})
			.catch(function () {
				attCycleLoading = false;
				renderAttendanceEnhancement();
			});
	}

	function openGraceInfoDialog(d) {
		var dlg = document.getElementById("aion-grace-info-dialog");
		if (!dlg) {
			dlg = document.createElement("dialog");
			dlg.id = "aion-grace-info-dialog";
			dlg.setAttribute("closedby", "any");
			dlg.className = "aion-dialog";
			dlg.style.cssText = "padding:0;border:none;border-radius:16px;max-width:360px;width:92%;background:#ffffff;box-shadow:0 20px 40px rgba(0,0,0,0.2);overscroll-behavior:contain;";
			document.body.appendChild(dlg);
			dlg.addEventListener("click", function (e) {
				if (e.target === dlg) {
					var rect = dlg.getBoundingClientRect();
					if (e.clientY < rect.top || e.clientX < rect.left || e.clientX > rect.right || e.clientY > rect.bottom) dlg.close();
					return;
				}
				if (e.target.closest && e.target.closest("#aion-grace-dlg-close")) dlg.close();
			});
		}

		var bodyHtml = "";
		if (!d || !d.grace_enabled) {
			bodyHtml = '<div style="padding:10px 12px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;font-size:12px;color:#475569;line-height:1.45;">Late entry marking is disabled for your shift, so grace limits and late LOP deductions do not apply.</div>';
		} else {
			bodyHtml = [
				'<div style="display:flex;flex-direction:column;gap:8px;font-size:12px;line-height:1.4;color:#334155;">',
				'  <div style="font-size:11px;color:#64748b;margin-top:-4px;">Examples shown below may vary by Shift Type.</div>',
				'  <div style="padding:9px 11px;border-radius:10px;background:#f0fdf4;border:1px solid #bbf7d0;">',
				'    <div style="font-weight:700;color:#15803d;margin-bottom:2px;">Grace Time</div>',
				'    <div>Allowed arrival buffer after shift start; counts as On Time.</div>',
				'    <div style="margin-top:3px;font-size:11px;color:#166534;"><b>Example:</b> 9:00 to 9:15</div>',
				'  </div>',
				'  <div style="padding:9px 11px;border-radius:10px;background:#ecfeff;border:1px solid #a5f3fc;">',
				'    <div style="font-weight:700;color:#0891b2;margin-bottom:2px;">Grace Days</div>',
				'    <div>Monthly allowance for late arrivals within the time limit (0 LOP).</div>',
				'    <div style="margin-top:3px;font-size:11px;color:#155e75;"><b>Example:</b> Grace Days is 5 (above 9:15 to 9:30)</div>',
				'  </div>',
				'  <div style="padding:9px 11px;border-radius:10px;background:#fffbeb;border:1px solid #fde68a;">',
				'    <div style="font-weight:700;color:#b45309;margin-bottom:2px;">Exceeded Grace</div>',
				'    <div>Late arrivals after monthly grace days are used mark Half-Day LOP.</div>',
				'    <div style="margin-top:3px;font-size:11px;color:#92400e;"><b>Example:</b> 6th day above 9:15 to 9:30</div>',
				'  </div>',
				'  <div style="padding:9px 11px;border-radius:10px;background:#fef2f2;border:1px solid #fecaca;">',
				'    <div style="font-weight:700;color:#b91c1c;margin-bottom:2px;">Above Time Limit</div>',
				'    <div>Arrivals past the late time limit bypass grace and mark Half-Day LOP (won&apos;t come under Grace Days).</div>',
				'    <div style="margin-top:3px;font-size:11px;color:#991b1b;"><b>Example:</b> Above 9:30</div>',
				'  </div>',
				'</div>',
			].join("\n");
		}

		dlg.innerHTML = [
			'<div style="padding:16px;">',
			'  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;">',
			'    <span style="font-size:15px;font-weight:700;color:#0f172a;">Grace &amp; Late Policy</span>',
			'    <button id="aion-grace-dlg-close" type="button" style="width:28px;height:28px;border-radius:9999px;border:none;background:#f1f5f9;color:#475569;cursor:pointer;">✕</button>',
			'  </div>',
			'  ' + bodyHtml,
			'</div>',
		].join("\n");
		try { if (!dlg.open) dlg.showModal(); } catch (e) { dlg.setAttribute("open", "true"); }
	}

	function openAttendanceDayDialog(dateStr) {
		var dlg = document.getElementById("aion-att-day-dialog");
		if (!dlg) {
			dlg = document.createElement("dialog");
			dlg.id = "aion-att-day-dialog";
			dlg.setAttribute("closedby", "any");
			dlg.className = "aion-dialog";
			dlg.style.cssText = "padding:0;border:none;border-radius:18px 18px 0 0;max-width:440px;width:100%;margin:auto auto 0 auto;background:#ffffff;box-shadow:0 -10px 30px rgba(0,0,0,0.18);overscroll-behavior:contain;";
			document.body.appendChild(dlg);

			dlg.addEventListener("click", function (e) {
				if (e.target === dlg) {
					var rect = dlg.getBoundingClientRect();
					if (e.clientY < rect.top || e.clientX < rect.left || e.clientX > rect.right) dlg.close();
					return;
				}
				if (e.target.closest && e.target.closest("#aion-att-dlg-close")) dlg.close();
			});
		}

		dlg.innerHTML = '<div style="padding:18px;"><div class="aion-skeleton" style="height:24px;width:60%;margin-bottom:10px;border-radius:8px;"></div><div class="aion-skeleton" style="height:64px;border-radius:12px;"></div></div>';
		try { if (!dlg.open) dlg.showModal(); } catch (e) { dlg.setAttribute("open", "true"); }

		fetch("/api/method/hrms_custom.api.pwa_sync.get_my_checkin_day", {
			method: "POST",
			headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": getCsrf() },
			body: JSON.stringify({ date: dateStr }),
		})
			.then(function (r) { return r.json(); })
			.then(function (res) {
				var d = res && res.message;
				if (!d) throw new Error("Unable to load attendance logs.");

				var attSt = d.attendance_status || "No Attendance record";
				var attPillStyle = attSt === "Present" || attSt === "Work From Home"
					? "background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;"
					: (attSt === "Half Day"
						? "background:#fffbeb;color:#b45309;border:1px solid #fde68a;"
						: (attSt === "Absent"
							? "background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;"
							: (attSt === "On Leave"
								? "background:#eef2ff;color:#4338ca;border:1px solid #c7d2fe;"
								: "background:#f1f5f9;color:#475569;border:1px solid #e2e8f0;")));

				var hasIn = Boolean(d.first_in_12h || d.first_in);
				var hasOut = Boolean(d.last_out_12h || d.last_out);
				var inTileHtml = hasIn
					? '<span style="font-size:12px;font-weight:700;color:#0f172a;">' + escapeHtml(d.first_in_12h || d.first_in) + '</span>'
					: (hasOut
						? '<span style="font-size:12px;font-weight:700;color:#dc2626;">Missing</span>'
						: '<span style="font-size:12px;font-weight:700;color:#64748b;">—</span>');
				var outTileHtml = hasOut
					? '<span style="font-size:12px;font-weight:700;color:#0f172a;">' + escapeHtml(d.last_out_12h || d.last_out) + (d.last_out_auto_closed ? ' <span style="font-size:10px;color:#b45309;">(Auto)</span>' : '') + '</span>'
					: (hasIn
						? '<span style="font-size:12px;font-weight:700;color:#dc2626;">Missing</span>'
						: '<span style="font-size:12px;font-weight:700;color:#64748b;">—</span>');

				var lateBadgeHtml = '<span style="font-size:12px;font-weight:700;color:#64748b;">—</span>';
				if (d.late_status) {
					var lateStyle = d.late_status === "Above Time Limit"
						? "background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;"
						: (d.late_status === "Grace Exceeded"
							? "background:#fffbeb;color:#b45309;border:1px solid #fde68a;"
							: (d.late_status === "Grace Used"
								? "background:#ecfeff;color:#0891b2;border:1px solid #a5f3fc;"
								: "background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;"));
					lateBadgeHtml = '<span style="display:inline-block;padding:2px 6px;border-radius:6px;font-size:10.5px;font-weight:700;' + lateStyle + '">' + escapeHtml(d.late_status) + '</span>';
				}

				var reqItems = [];
				(d.leaves || []).forEach(function (lv) {
					var dLbl = lv.half_day ? "0.5d" : "1.0d";
					reqItems.push({ label: "Leave: " + (lv.leave_type || "Leave") + " (" + dLbl + ")", status: lv.status || "Pending" });
				});
				(d.requests || []).forEach(function (rq) {
					reqItems.push({ label: "Request: " + (rq.reason || "Attendance Request"), status: rq.status || "Pending" });
				});
				var reqsHtml = reqItems.length
					? ('<div style="display:flex;flex-direction:column;gap:6px;margin-bottom:12px;">' + reqItems.map(function (it) {
						var stCol = it.status === "Approved"
							? "background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;"
							: (it.status === "Rejected"
								? "background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;"
								: "background:#fffbeb;color:#b45309;border:1px solid #fde68a;");
						return '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;font-size:12px;"><span style="font-weight:600;color:#334155;">' + escapeHtml(it.label) + '</span><span style="padding:2px 8px;border-radius:9999px;font-size:10.5px;font-weight:700;white-space:nowrap;' + stCol + '">' + escapeHtml(it.status) + '</span></div>';
					}).join("") + '</div>')
					: "";

				var logs = d.logs || [];
				var logsHtml = logs.length
					? logs.map(function (l) {
						var ioStyle = l.log_type === "IN" ? "background:#ecfdf5;color:#047857;" : "background:#eff6ff;color:#1d4ed8;";
						return [
							'<div style="padding:8px 12px;display:grid;grid-template-columns:68px 48px 1fr;align-items:center;gap:8px;font-size:12px;border-bottom:1px solid #f1f5f9;">',
							'  <span style="font-family:monospace;font-weight:600;color:#0f172a;">' + escapeHtml(l.time_str || l.time || "") + '</span>',
							'  <span style="padding:2px 6px;border-radius:6px;font-size:10px;font-weight:700;text-align:center;' + ioStyle + '">' + escapeHtml(l.log_type || "LOG") + '</span>',
							'  <span style="color:#64748b;text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + escapeHtml(l.location || l.device_id || "—") + '</span>',
							'</div>',
						].join("\n");
					}).join("\n")
					: '<div style="padding:12px;text-align:center;font-size:12px;color:#64748b;">No check-in/out logs for this date.</div>';

				dlg.innerHTML = [
					'<div style="padding:16px 16px 24px 16px;">',
					'  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:12px;">',
					'    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0;">',
					'      <span style="font-size:15px;font-weight:700;color:#0f172a;">' + escapeHtml(dateStr) + '</span>',
					'      <span style="padding:3px 9px;border-radius:9999px;font-size:11px;font-weight:700;white-space:nowrap;' + attPillStyle + '">' + escapeHtml(attSt) + '</span>',
					'    </div>',
					'    <div style="display:flex;align-items:center;gap:8px;flex-shrink:0;">',
					'      <span style="font-size:12px;color:#64748b;white-space:nowrap;">Total: <b style="color:#0f172a;">' + escapeHtml(d.effective_duration || d.total_duration || "—") + '</b></span>',
					'      <button id="aion-att-dlg-close" style="width:28px;height:28px;border-radius:9999px;border:none;background:#f1f5f9;color:#475569;cursor:pointer;">✕</button>',
					'    </div>',
					'  </div>',
					'  <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:12px;">',
					'    <div style="padding:9px 10px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;"><div style="font-size:10px;font-weight:600;color:#64748b;text-transform:uppercase;margin-bottom:4px;">Check-In</div>' + inTileHtml + '</div>',
					'    <div style="padding:9px 10px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;"><div style="font-size:10px;font-weight:600;color:#64748b;text-transform:uppercase;margin-bottom:4px;">Check-Out</div>' + outTileHtml + '</div>',
					'    <div style="padding:9px 10px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;"><div style="font-size:10px;font-weight:600;color:#64748b;text-transform:uppercase;margin-bottom:4px;">Arrival Status</div>' + lateBadgeHtml + '</div>',
					'  </div>',
					reqsHtml,
					'  <div style="border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">' + logsHtml + '</div>',
					'</div>',
				].join("\n");
			})
			.catch(function (err) {
				dlg.innerHTML = '<div style="padding:18px;font-size:13px;color:#dc2626;display:flex;justify-content:space-between;"><span>' + escapeHtml(err.message || "Error") + '</span><button id="aion-att-dlg-close">Close</button></div>';
			});
	}

	function findAttendanceIonContent() {
		var all = document.querySelectorAll("ion-content");
		for (var i = all.length - 1; i >= 0; i--) {
			var el = all[i];
			if (el.closest && el.closest(".ion-page-hidden")) continue;
			var page = el.closest && el.closest(".ion-page");
			if (page && page.classList.contains("ion-page-hidden")) continue;
			if (el.offsetParent === null && (!page || page.style.display === "none")) continue;
			if (el.querySelector("#open-checkin-modal") || (el.textContent || "").indexOf("Quick Links") !== -1) continue;
			if ((el.textContent || "").indexOf("Attendance Calendar") !== -1 || el.querySelector("[data-pwa-att='1']")) {
				return el;
			}
		}
		return null;
	}

	function renderAttendanceEnhancement() {
		if (!isAttendanceDashboardRoute()) return;

		var attIon = findAttendanceIonContent();
		var bodyContainer = attIon ? attIon.querySelector(".flex.flex-col.gap-7, .flex.flex-col.p-4, .p-4") : null;
		if (!bodyContainer) return;

		// Hide stock AttendanceCalendar block while keeping Request Attendance button
		for (var i = 0; i < bodyContainer.children.length; i++) {
			var child = bodyContainer.children[i];
			if ((child.textContent || "").indexOf("Attendance Calendar") !== -1 && !child.hasAttribute("data-pwa-att")) {
				child.style.display = "none";
			}
		}

		var host = bodyContainer.querySelector("[data-pwa-att='1']");
		if (!host) {
			host = document.createElement("div");
			host.setAttribute("data-pwa-att", "1");
			host.style.cssText = "display:flex;flex-direction:column;gap:12px;width:100%;";
			bodyContainer.insertBefore(host, bodyContainer.firstChild);

			host.addEventListener("click", function (e) {
				if (e.target.closest("#aion-grace-info-btn") && attCycleData) {
					e.preventDefault(); openGraceInfoDialog(attCycleData); return;
				}
				if (e.target.closest("#aion-my-team-pill")) {
					e.preventDefault();
					if (window.aionionOpenMyTeam) window.aionionOpenMyTeam();
					return;
				}
				if (e.target.closest("#aion-cyc-prev") && attCycleData) {
					e.preventDefault(); loadAttendanceCycleSummary(attCycleData.prev_ref_date); return;
				}
				if (e.target.closest("#aion-cyc-next") && attCycleData) {
					e.preventDefault(); loadAttendanceCycleSummary(attCycleData.next_ref_date); return;
				}
				if (e.target.closest("[data-aion-legend-clear]")) {
					e.preventDefault();
					attActiveLegend = null;
					renderAttendanceEnhancement();
					return;
				}
				var leg = e.target.closest("[data-aion-legend]");
				if (leg) {
					var k = leg.getAttribute("data-aion-legend");
					attActiveLegend = (attActiveLegend === k) ? null : k;
					renderAttendanceEnhancement();
					return;
				}
				var dayBtn = e.target.closest("[data-aion-calday]");
				if (dayBtn && !dayBtn.disabled) {
					openAttendanceDayDialog(dayBtn.getAttribute("data-aion-calday"));
				}
			});
		}

		if (!attCycleData && !attCycleLoading) {
			loadAttendanceCycleSummary();
			return;
		}

		if (attCycleLoading || !attCycleData) {
			if (host.getAttribute("data-att-key") === "loading") return;
			host.setAttribute("data-att-key", "loading");
			host.innerHTML = '<div class="aion-skeleton" style="height:104px;border-radius:14px;"></div><div class="aion-skeleton" style="height:260px;border-radius:14px;"></div>';
			return;
		}

		var d = attCycleData;
		var lcKey = d.legend_counts
			? [d.legend_counts.present || 0, d.legend_counts.grace || 0, d.legend_counts.lop || 0, d.legend_counts.leave || 0, d.legend_counts.absent || 0, d.legend_counts.wo || 0].join(",")
			: "";
		var attRenderKey = [
			d.cycle_start || "",
			d.cycle_end || "",
			attActiveLegend || "",
			window.aionionIsTeamManager ? "1" : "0",
			d.grace_used || 0,
			d.exceeded_grace_count || 0,
			d.above_time_limit_count || 0,
			lcKey,
		].join("|");
		if (host.getAttribute("data-att-key") === attRenderKey) return;
		host.setAttribute("data-att-key", attRenderKey);
		var dotColorMap = {
			present: "#10b981",
			grace: "#06b6d4",
			lop: "#f59e0b",
			leave: "#6366f1",
			absent: "#dc2626",
			wo: "#94a3b8",
			future: "transparent",
			none: "transparent",
		};

		// Inject <progress> styling once for Cycle Summary meter
		if (!document.getElementById("aion-grace-progress-css")) {
			var pgStyle = document.createElement("style");
			pgStyle.id = "aion-grace-progress-css";
			pgStyle.textContent = "progress.aion-grace-meter{appearance:none;border:0 solid;overflow:clip;width:100%;height:7px;border-radius:9999px;background:#e2e8f0;display:block;}progress.aion-grace-meter::-webkit-progress-bar{background:transparent;}progress.aion-grace-meter::-webkit-progress-value{background:var(--aion-meter-color,#0891b2);border-radius:9999px;transition:inline-size .25s ease;}progress.aion-grace-meter::-moz-progress-bar{background:var(--aion-meter-color,#0891b2);border-radius:9999px;transition:inline-size .25s ease;}";
			document.head.appendChild(pgStyle);
		}

		// Cycle Grace Card (NEVER show Shift Name or Shift Time!)
		var pct = d.max_grace_days > 0 ? Math.min(100, Math.round((d.grace_used / d.max_grace_days) * 100)) : 0;
		var isExhausted = d.max_grace_days > 0 && d.grace_remaining <= 0;
		var isNearLimit = d.max_grace_days > 0 && pct >= 80;
		var meterColor = d.max_grace_days <= 0 ? "#94a3b8" : (isExhausted ? "#dc2626" : (isNearLimit ? "#d97706" : "#0891b2"));
		var badgeStyle = d.max_grace_days <= 0
			? "background:#f1f5f9;color:#475569;"
			: (isExhausted ? "background:#fef2f2;color:#b91c1c;" : (isNearLimit ? "background:#fffbeb;color:#b45309;" : "background:#ecfeff;color:#0891b2;"));
		var graceValHtml = d.max_grace_days > 0
			? ('<span style="padding:2px 8px;border-radius:9999px;font-size:11px;font-weight:700;' + badgeStyle + '">' + d.grace_remaining + ' left · ' + d.grace_used + '/' + d.max_grace_days + ' used</span>')
			: '<span style="padding:2px 8px;border-radius:9999px;font-size:11px;font-weight:600;' + badgeStyle + '">0 grace days allowed</span>';
		var graceCaption = d.max_grace_days <= 0
			? "Your shift has 0 grace days — late arrivals mark 0.5d LOP."
			: (isExhausted
				? "Grace exhausted — next late arrival marks 0.5d LOP."
				: "Within monthly grace allowance — 0 LOP deducted.");
		var exActive = d.exceeded_grace_count > 0;
		var limActive = d.above_time_limit_count > 0;
		var graceBlock = d.grace_enabled
			? [
				'<div style="padding:10px 12px;border-radius:11px;background:#f8fafc;border:1px solid #e2e8f0;margin-bottom:9px;">',
				'  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:12px;margin-bottom:7px;">',
				'    <span style="font-weight:600;color:#475569;">Grace Balance</span>',
				'    ' + graceValHtml,
				'  </div>',
				'  <progress class="aion-grace-meter" value="' + (d.max_grace_days > 0 ? d.grace_used : 0) + '" max="' + (d.max_grace_days > 0 ? d.max_grace_days : 1) + '" aria-label="Grace days used" style="--aion-meter-color:' + meterColor + ';margin-bottom:6px;"></progress>',
				'  <div style="font-size:11px;color:#64748b;line-height:1.35;">' + graceCaption + '</div>',
				'</div>',
				'<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:11px;">',
				'  <div style="padding:9px 10px;border-radius:10px;background:' + (exActive ? "#fef2f2" : "#f8fafc") + ';border:1px solid ' + (exActive ? "#fecaca" : "#e2e8f0") + ';">',
				'    <div style="color:#64748b;font-weight:500;">Exceeded Grace</div>',
				'    <div style="font-size:13px;font-weight:700;color:' + (exActive ? "#b91c1c" : "#0f172a") + ';margin-top:2px;">' + d.exceeded_grace_count + ' day</div>',
				'    <div style="font-size:11px;font-weight:600;color:' + (exActive ? "#dc2626" : "#64748b") + ';">' + d.exceeded_grace_lop_days + 'd LOP</div>',
				'  </div>',
				'  <div style="padding:9px 10px;border-radius:10px;background:' + (limActive ? "#fef2f2" : "#f8fafc") + ';border:1px solid ' + (limActive ? "#fecaca" : "#e2e8f0") + ';">',
				'    <div style="color:#64748b;font-weight:500;">Above Time Limit</div>',
				'    <div style="font-size:13px;font-weight:700;color:' + (limActive ? "#b91c1c" : "#0f172a") + ';margin-top:2px;">' + d.above_time_limit_count + ' day</div>',
				'    <div style="font-size:11px;font-weight:600;color:' + (limActive ? "#dc2626" : "#64748b") + ';">' + d.above_time_limit_lop_days + 'd LOP</div>',
				'  </div>',
				'</div>',
			].join("\n")
			: '<div style="padding:10px 12px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;font-size:12px;color:#64748b;">Grace Balance: <b style="color:#0f172a;">Grace N/A</b> (late marking disabled)</div>';

		var otherDed = (d.missing_checkout_lop_days > 0 || d.absent_lwp_days > 0)
			? '<div style="padding-top:8px;margin-top:8px;border-top:1px solid #f1f5f9;display:flex;justify-content:space-between;font-size:11px;color:#475569;"><span>Missing Out: <b>' + d.missing_checkout_lop_days + 'd LOP</b></span><span>Absent / LWP: <b>' + d.absent_lwp_days + 'd</b></span></div>'
			: '';

		// Build 26th-25th Calendar Grid (Mon-Sun aligned)
		var startParts = d.cycle_start.split("-");
		var endParts = d.cycle_end.split("-");
		var startDt = new Date(parseInt(startParts[0], 10), parseInt(startParts[1], 10) - 1, parseInt(startParts[2], 10));
		var endDt = new Date(parseInt(endParts[0], 10), parseInt(endParts[1], 10) - 1, parseInt(endParts[2], 10));
		var firstMonOffset = (startDt.getDay() + 6) % 7;
		var calCells = [];
		for (var pad = 0; pad < firstMonOffset; pad++) {
			calCells.push('<div style="height:40px;"></div>');
		}
		var cursor = new Date(startDt.getTime());
		while (cursor <= endDt) {
			var ymd = cursor.getFullYear() + "-" + ("0" + (cursor.getMonth() + 1)).slice(-2) + "-" + ("0" + cursor.getDate()).slice(-2);
			var st = (d.day_statuses && d.day_statuses[ymd]) || { kind: "none" };
			var isFuture = st.kind === "future";
			var dimmed = attActiveLegend && st.kind !== attActiveLegend;
			var dot = dotColorMap[st.kind] || "transparent";
			calCells.push([
				'<button type="button" data-aion-calday="' + ymd + '" ' + (isFuture ? "disabled" : "") + ' style="height:40px;border-radius:10px;border:none;background:transparent;display:flex;flex-direction:column;align-items:center;justify-content:center;cursor:' + (isFuture ? "default" : "pointer") + ';opacity:' + (isFuture ? "0.35" : (dimmed ? "0.25" : "1")) + ';padding:0;">',
				'  <span style="font-size:12px;font-weight:600;color:#0f172a;line-height:1;">' + cursor.getDate() + '</span>',
				'  <span style="width:6px;height:6px;border-radius:9999px;margin-top:5px;background:' + dot + ';"></span>',
				'</button>',
			].join("\n"));
			cursor.setDate(cursor.getDate() + 1);
		}

		// 2x3 Interactive Legend Pills
		var lc = d.legend_counts || {};
		var legDefs = [
			{ k: "present", label: "Present", count: lc.present || 0, dot: "#10b981", active: "border:1.5px solid #10b981;background:#ecfdf5;" },
			{ k: "grace", label: "Grace", count: lc.grace || 0, dot: "#06b6d4", active: "border:1.5px solid #0891b2;background:#ecfeff;", hide: !d.grace_enabled },
			{ k: "lop", label: "Half-Day LOP", count: lc.lop || 0, dot: "#f59e0b", active: "border:1.5px solid #f59e0b;background:#fffbeb;" },
			{ k: "leave", label: "Leave / WFH", count: lc.leave || 0, dot: "#6366f1", active: "border:1.5px solid #6366f1;background:#eef2ff;" },
			{ k: "absent", label: "Absent / LWP", count: lc.absent || 0, dot: "#dc2626", active: "border:1.5px solid #dc2626;background:#fef2f2;" },
			{ k: "wo", label: "WO / Holiday", count: lc.wo || 0, dot: "#94a3b8", active: "border:1.5px solid #64748b;background:#f1f5f9;" },
		].filter(function (x) { return !x.hide; });

		var myTeamBtn = window.aionionIsTeamManager
			? '<button id="aion-my-team-pill" type="button" style="padding:4px 10px;border-radius:9999px;border:1px solid #bfdbfe;background:#eff6ff;color:#1d4ed8;font-size:11px;font-weight:600;cursor:pointer;">My Team</button>'
			: '';

		host.innerHTML = [
			'<div style="display:flex;align-items:center;justify-content:space-between;">',
			'  <div style="font-size:15px;font-weight:700;color:#0f172a;">Attendance Calendar</div>',
			'  ' + myTeamBtn,
			'</div>',
			'<div style="padding:14px;background:#ffffff;border-radius:14px;border:1px solid #e2e8f0;">',
			'  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">',
			'    <div style="display:flex;align-items:center;gap:6px;">',
			'      <span style="font-size:13px;font-weight:700;color:#0f172a;">Cycle Summary</span>',
			'      <button id="aion-grace-info-btn" type="button" aria-label="Grace rules info" style="width:18px;height:18px;border-radius:9999px;border:1px solid #cbd5e1;background:#f8fafc;color:#475569;font-size:11px;font-weight:700;line-height:1;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;padding:0;">i</button>',
			'    </div>',
			'    <span style="padding:3px 9px;border-radius:9999px;background:#f1f5f9;font-size:11px;font-weight:600;color:#475569;">' + escapeHtml(d.cycle_label) + '</span>',
			'  </div>',
			graceBlock,
			otherDed,
			'</div>',
			'<div style="padding:14px;background:#ffffff;border-radius:14px;border:1px solid #e2e8f0;">',
			'  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">',
			'    <button id="aion-cyc-prev" type="button" style="width:28px;height:28px;border-radius:9999px;border:none;background:#f8fafc;color:#475569;cursor:pointer;">‹</button>',
			'    <span style="font-size:13px;font-weight:700;color:#0f172a;">' + escapeHtml(d.cycle_label) + '</span>',
			'    <button id="aion-cyc-next" type="button" style="width:28px;height:28px;border-radius:9999px;border:none;background:#f8fafc;color:#475569;cursor:pointer;">›</button>',
			'  </div>',
			'  <div style="display:grid;grid-template-columns:repeat(7,1fr);gap:2px;text-align:center;font-size:10px;font-weight:700;color:#94a3b8;margin-bottom:4px;">',
			'    <span>M</span><span>T</span><span>W</span><span>T</span><span>F</span><span>S</span><span>S</span>',
			'  </div>',
			'  <div style="display:grid;grid-template-columns:repeat(7,1fr);gap:2px;text-align:center;">',
			calCells.join("\n"),
			'  </div>',
			'  <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-top:10px;padding-top:10px;border-top:1px solid #f1f5f9;">',
			attActiveLegend ? ('  <div style="grid-column:1 / -1;display:flex;align-items:center;justify-content:space-between;padding:4px 8px;border-radius:8px;background:#f8fafc;border:1px solid #e2e8f0;font-size:11px;color:#475569;"><span>Filtering calendar by <b>' + escapeHtml((legDefs.find(function (x) { return x.k === attActiveLegend; }) || {}).label || attActiveLegend) + '</b></span><button type="button" data-aion-legend-clear="1" style="border:none;background:none;color:#1d4ed8;font-weight:600;font-size:11px;cursor:pointer;padding:0;">Show all</button></div>') : '',
			legDefs.map(function (it) {
				var stStyle = (attActiveLegend === it.k) ? it.active : "border:1px solid #f1f5f9;background:#f8fafc;";
				return '<button type="button" data-aion-legend="' + it.k + '" style="padding:6px 9px;border-radius:9px;display:flex;align-items:center;justify-content:space-between;font-size:11px;color:#334155;cursor:pointer;' + stStyle + '"><span style="display:flex;align-items:center;gap:6px;"><span style="width:7px;height:7px;border-radius:9999px;background:' + it.dot + ';"></span><span>' + it.label + '</span></span><b style="color:#0f172a;">' + it.count + '</b></button>';
			}).join("\n"),
			'  </div>',
			d.grace_enabled ? '  <div style="margin-top:8px;font-size:11px;color:#64748b;line-height:1.35;"><span style="display:inline-block;width:6px;height:6px;border-radius:9999px;background:#06b6d4;vertical-align:middle;margin-right:5px;"></span><b style="color:#475569;">Grace:</b> Late check-in covered by monthly grace allowance (no LOP).</div>' : '',
			'</div>',
		].join("\n");
	}

	// =========================================================================
	// 7. SALARY PRIVACY EYE TOGGLE (Default ON, Scoped Strictly to Salary Section)
	// =========================================================================
	var CURRENCY_REGEX = /(?:₹|INR|Rs\.?|USD|\$|€|£|¥)\s*[\d,]+(?:\.\d+)?/g;

	function makeEyeButtonHtml() {
		var eyeSvg = salaryHidden
			? '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9.88 9.88a3 3 0 1 0 4.24 4.24"/><path d="M10.73 5.08A10.43 10.43 0 0 1 12 5c7 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68"/><path d="M6.61 6.61A13.526 13.526 0 0 0 2 12s3 7 10 7a9.74 9.74 0 0 0 5.39-1.61"/><line x1="2" y1="2" x2="22" y2="22"/></svg>'
			: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>';
		return eyeSvg + '<span>' + (salaryHidden ? "Show" : "Hide") + '</span>';
	}

	function applySalaryPrivacy() {
		if (!isSalaryRoute()) {
			document.documentElement.classList.remove("aion-salary-route");
			return;
		}
		document.documentElement.classList.add("aion-salary-route");

		var detailEyeBtn = document.querySelector("[data-aion-salary-detail-eye='1']");
		if (isSalaryDashboardRoute()) {
			if (detailEyeBtn) detailEyeBtn.remove();
			var dashIon = getVisibleIonContent("Payroll") || getVisibleIonContent("Year To Date") || getVisibleIonContent();
			var eyeBtn = dashIon ? dashIon.querySelector("[data-aion-salary-eye='1']") : null;
			if (dashIon) {
				var spans = dashIon.querySelectorAll("span");
				for (var i = 0; i < spans.length; i++) {
					if ((spans[i].textContent || "").trim() === "Year To Date" && spans[i].parentElement) {
						var row = spans[i].parentElement.querySelector(".aion-ytd-head");
						if (!row) {
							row = document.createElement("div");
							row.className = "aion-ytd-head";
							row.style.cssText = "display:flex;align-items:center;justify-content:space-between;width:100%;";
							spans[i].parentElement.insertBefore(row, spans[i]);
							row.appendChild(spans[i]);
						}
						if (!eyeBtn) {
							eyeBtn = document.createElement("button");
							eyeBtn.setAttribute("data-aion-salary-eye", "1");
							eyeBtn.type = "button";
							eyeBtn.style.cssText = "display:inline-flex;align-items:center;gap:5px;padding:4px 10px;border-radius:9999px;border:1px solid #cbd5e1;background:#f8fafc;color:#334155;font-size:11px;font-weight:600;cursor:pointer;";
							eyeBtn.onclick = function () {
								salaryHidden = !salaryHidden;
								applySalaryPrivacy();
							};
							row.appendChild(eyeBtn);
						}
						break;
					}
				}
			}

			// Walk text nodes inside dashIon safely (never break WeakMap on fiscal year change)
			var matchedCurrencyCount = 0;
			if (dashIon && salaryTextRawMap) {
				var walker = document.createTreeWalker(dashIon, NodeFilter.SHOW_TEXT, null, false);
				var tn;
				while ((tn = walker.nextNode())) {
					var val = tn.nodeValue || "";
					var isMasked = val.indexOf("••••••") !== -1;
					CURRENCY_REGEX.lastIndex = 0;
					if (CURRENCY_REGEX.test(val) && !isMasked) {
						CURRENCY_REGEX.lastIndex = 0;
						salaryTextRawMap.set(tn, val);
					}
					var orig = salaryTextRawMap.get(tn);
					if (orig) {
						matchedCurrencyCount++;
						CURRENCY_REGEX.lastIndex = 0;
						var nextVal = salaryHidden ? orig.replace(CURRENCY_REGEX, "₹ ••••••") : orig;
						if (tn.nodeValue !== nextVal) tn.nodeValue = nextVal;
					}
				}
			}

			// Fallback if YTD is hidden (e.g. only salary slip / payroll period card present)
			if (!eyeBtn && dashIon && matchedCurrencyCount > 0) {
				var contentBody = dashIon.querySelector(".p-4, .flex.flex-col");
				if (contentBody) {
					var eyeWrap = contentBody.querySelector(".aion-salary-eye-row");
					if (!eyeWrap) {
						eyeWrap = document.createElement("div");
						eyeWrap.className = "aion-salary-eye-row";
						eyeWrap.style.cssText = "display:flex;justify-content:flex-end;width:100%;padding:12px 16px 0 16px;margin-bottom:0;box-sizing:border-box;position:relative;z-index:20;";
						contentBody.insertBefore(eyeWrap, contentBody.firstChild);
					}
					eyeBtn = document.createElement("button");
					eyeBtn.setAttribute("data-aion-salary-eye", "1");
					eyeBtn.type = "button";
					eyeBtn.style.cssText = "display:inline-flex;align-items:center;gap:5px;padding:5px 11px;border-radius:9999px;border:1px solid #cbd5e1;background:#ffffff;color:#334155;font-size:11px;font-weight:600;cursor:pointer;box-shadow:0 1px 2px rgba(15,23,42,0.05);";
					eyeBtn.onclick = function () {
						salaryHidden = !salaryHidden;
						applySalaryPrivacy();
					};
					eyeWrap.appendChild(eyeBtn);
				}
			}
			if (eyeBtn) {
				var noSlips = dashIon && (dashIon.textContent || "").indexOf("No salary slips found") !== -1 && matchedCurrencyCount === 0;
				var nextDisp = noSlips ? "none" : "inline-flex";
				if (eyeBtn.style.display !== nextDisp) eyeBtn.style.display = nextDisp;
				var eyeStateKey = salaryHidden ? "1" : "0";
				if (eyeBtn.getAttribute("data-eye-state") !== eyeStateKey) {
					eyeBtn.setAttribute("data-eye-state", eyeStateKey);
					eyeBtn.innerHTML = makeEyeButtonHtml();
				}
			}
		} else if (isSalaryDetailRoute()) {
			var detailPage = getVisibleIonContent();
			if (detailPage && !detailEyeBtn) {
				detailEyeBtn = document.createElement("button");
				detailEyeBtn.setAttribute("data-aion-salary-detail-eye", "1");
				detailEyeBtn.type = "button";
				detailEyeBtn.style.cssText = "position:fixed;bottom:74px;right:16px;z-index:9995;display:inline-flex;align-items:center;gap:5px;padding:8px 13px;border-radius:9999px;border:1px solid #cbd5e1;background:#0f172a;color:#ffffff;font-size:12px;font-weight:600;box-shadow:0 8px 18px rgba(0,0,0,0.2);cursor:pointer;";
				detailEyeBtn.onclick = function () {
					salaryHidden = !salaryHidden;
					applySalaryPrivacy();
				};
				document.body.appendChild(detailEyeBtn);
			}
			if (detailEyeBtn) {
				var detEyeState = salaryHidden ? "1" : "0";
				if (detailEyeBtn.getAttribute("data-eye-state") !== detEyeState) {
					detailEyeBtn.setAttribute("data-eye-state", detEyeState);
					detailEyeBtn.innerHTML = makeEyeButtonHtml();
				}
			}

			// Mask readonly inputs/tables cleanly via CSS (zero Vue v-model mutation!)
			if (detailPage) {
				detailPage.querySelectorAll("input, textarea, td, span").forEach(function (el) {
					var labelText = "";
					var fld = el.closest(".flex.flex-col");
					if (fld && fld.querySelector("label")) labelText = fld.querySelector("label").textContent || "";
					var txt = el.value !== undefined ? String(el.value || "") : (el.textContent || "");
					var isSensitiveField = /(Pay|Amount|Gross|Net|Deduction|Earning|Total in Words|Rupees|Bank Account|CTC|Tax|PF|ESI|Salary)/i.test(labelText) || CURRENCY_REGEX.test(txt);
					CURRENCY_REGEX.lastIndex = 0;
					if (isSensitiveField) {
						if (salaryHidden) el.classList.add("aion-salary-blur");
						else el.classList.remove("aion-salary-blur");
					}
				});
			}
		}
	}

	// =========================================================================
	// 8. LEAVES, FORMS, NOTIFICATIONS & PROFILE POLISH
	// =========================================================================
	function polishLeavesEmptyState() {
		if (!isLeavesDashboardRoute()) return;
		var ion = getVisibleIonContent("Leave Balance");
		if (!ion) return;

		var heading = null;
		var els = ion.querySelectorAll("div, h2, h3, span");
		for (var i = 0; i < els.length; i++) {
			if ((els[i].textContent || "").trim() === "Leave Balance") {
				heading = els[i];
				break;
			}
		}
		if (!heading || !heading.parentElement) return;

		var headerRow = heading.parentElement;
		var isHeaderRow = (headerRow.textContent || "").indexOf("View Leave History") !== -1 && headerRow.parentElement;
		var section = isHeaderRow ? headerRow.parentElement : headerRow;
		var anchor = isHeaderRow ? headerRow : heading;

		var hasCards = false;
		var sib = anchor.nextElementSibling;
		while (sib) {
			if (!sib.hasAttribute("data-aion-leave-empty")) {
				if (sib.querySelector && sib.querySelector(".bg-white.rounded, .rounded-lg, .border, svg")) {
					hasCards = true;
					break;
				}
				var txt = (sib.textContent || "").trim();
				if (txt.length > 0 && !/^(Request a Leave|Recent Leaves|My Leaves|Upcoming Holidays)/i.test(txt)) {
					if (/balance/i.test(txt) || (sib.className || "").indexOf("bg-white") !== -1) {
						hasCards = true;
						break;
					}
				}
			}
			sib = sib.nextElementSibling;
		}

		var existingEmpty = ion.querySelector("[data-aion-leave-empty]");
		if (hasCards) {
			if (existingEmpty) existingEmpty.remove();
			return;
		}
		if (existingEmpty) return;

		var empty = document.createElement("div");
		empty.setAttribute("data-aion-leave-empty", "1");
		empty.style.cssText = "margin:8px 0 4px 0;padding:16px;border-radius:12px;background:#ffffff;border:1px solid #e2e8f0;text-align:center;font-size:12px;color:#64748b;";
		empty.textContent = "No leave balances allocated yet";
		section.insertBefore(empty, anchor.nextSibling);
	}

	function showPwaToast(message, isError) {
		var existing = document.getElementById("aion-pwa-toast");
		if (existing) existing.remove();
		var toast = document.createElement("div");
		toast.id = "aion-pwa-toast";
		toast.setAttribute("role", "status");
		toast.style.cssText = "position:fixed;bottom:76px;left:50%;transform:translateX(-50%);z-index:99999;max-width:90vw;padding:10px 14px;border-radius:12px;font-size:12px;font-weight:600;box-shadow:0 8px 24px rgba(15,23,42,0.22);display:flex;align-items:center;gap:8px;transition:opacity 0.25s ease;" + (isError ? "background:#dc2626;color:#ffffff;" : "background:#0f172a;color:#ffffff;");
		var span = document.createElement("span");
		span.textContent = message || "";
		toast.appendChild(span);
		document.body.appendChild(toast);
		setTimeout(function () {
			toast.style.opacity = "0";
			setTimeout(function () { if (toast.parentNode) toast.parentNode.removeChild(toast); }, 250);
		}, 4000);
	}

	function hideShiftFilterInHistory() {
		var p = getPath();
		var isHistoryRoute = p.indexOf("/hrms/attendance-requests") !== -1 || p.indexOf("/hrms/leave") !== -1;
		if (!isHistoryRoute) return;
		var containers = document.querySelectorAll("ion-modal, [role='dialog'], .fixed");
		for (var i = 0; i < containers.length; i++) {
			var box = containers[i];
			var text = box.textContent || "";
			if (text.indexOf("Filters") === -1 || text.indexOf("Apply Filters") === -1) continue;
			var nodes = box.querySelectorAll("div, label, span");
			var hasDateFilter = false;
			var filtersHeading = null;
			for (var j = 0; j < nodes.length; j++) {
				var el = nodes[j];
				if (el.children && el.children.length > 0) continue;
				var txt = (el.textContent || "").trim();
				if (txt === "Filters" && !filtersHeading) filtersHeading = el;
				if (txt === "Shift") {
					var fieldWrap = el.closest(".flex.flex-col") || el.parentElement;
					if (fieldWrap && (fieldWrap.textContent || "").indexOf("Apply Filters") === -1) {
						fieldWrap.style.display = "none";
					}
				}
			}
			var inputs = box.querySelectorAll("input");
			for (var k = 0; k < inputs.length; k++) {
				if (inputs[k].offsetParent !== null && (inputs[k].value || "").trim()) {
					hasDateFilter = true;
					break;
				}
			}
			if (filtersHeading) {
				var badge = box.querySelector("[data-aion-filter-active]");
				if (hasDateFilter && !badge) {
					badge = document.createElement("span");
					badge.setAttribute("data-aion-filter-active", "1");
					badge.style.cssText = "margin-left:8px;padding:2px 8px;border-radius:9999px;background:#eff6ff;color:#1d4ed8;font-size:11px;font-weight:600;vertical-align:middle;";
					badge.textContent = "Active";
					filtersHeading.appendChild(badge);
				} else if (!hasDateFilter && badge) {
					badge.remove();
				}
			}
		}
	}

	function polishForms() {
		if (!isFormRoute()) return;
		document.querySelectorAll("button").forEach(function (b) {
			var txt = (b.textContent || "").trim();
			if (txt === "Save" && !b.closest("#compensatory-leave-page-container")) {
				b.textContent = "Submit Request";
			}
		});
		// Hide empty orphan Approval heading if present with no visible approver field
		document.querySelectorAll("h2, h3, div").forEach(function (el) {
			if ((el.textContent || "").trim() === "Approval" && el.parentElement) {
				var sib = el.nextElementSibling;
				if (!sib || (sib.textContent || "").trim() === "") {
					el.style.display = "none";
				}
			}
		});

		// New Leave Application Half-Day UX
		if (getPath().indexOf("/hrms/leave-applications/new") !== -1) {
			var ion = getVisibleIonContent("New Leave Application") || getVisibleIonContent();
			if (ion) {
				if (ion.getAttribute("data-aion-hd-wired") !== "1") {
					ion.setAttribute("data-aion-hd-wired", "1");
					var onLeaveChange = function () { setTimeout(polishForms, 30); };
					ion.addEventListener("change", onLeaveChange, true);
					ion.addEventListener("input", onLeaveChange, true);
				}

				var findFieldInput = function (labelText) {
					var labels = ion.querySelectorAll("label, span, div");
					for (var i = 0; i < labels.length; i++) {
						var lbl = labels[i];
						if (lbl.children && lbl.children.length > 1) continue;
						var raw = (lbl.textContent || "").replace("*", "").replace(/\s+/g, " ").trim();
						if (raw === labelText) {
							var wrap = lbl.closest(".form-control, .flex.flex-col") || lbl.parentElement;
							var inp = wrap ? wrap.querySelector("input") : null;
							if (inp) return { wrap: wrap, input: inp };
						}
					}
					return null;
				};

				var fromField = findFieldInput("From Date");
				var toField = findFieldInput("To Date");
				var hdField = findFieldInput("Half Day");
				var hdDateField = findFieldInput("Half Day Date");

				if (hdField && hdField.input) {
					var hdContainer = hdField.wrap;
					var hdHiddenByOptional = hdContainer && (hdContainer.style.display === "none" || hdContainer.offsetParent === null);
					var existingNote = ion.querySelector("[data-aion-halfday-note='1']");
					var isHalfDay = Boolean(hdField.input.checked) && !hdHiddenByOptional;

					if (!isHalfDay) {
						if (existingNote) existingNote.style.display = "none";
					} else {
						var fromVal = fromField && fromField.input ? (fromField.input.value || "").trim() : "";
						var toVal = toField && toField.input ? (toField.input.value || "").trim() : "";
						var isSingleDay = Boolean(fromVal && toVal && fromVal === toVal);

						if (hdDateField && hdDateField.wrap) {
							hdDateField.wrap.style.display = isSingleDay ? "none" : "";
						}

						if (!existingNote && hdContainer && hdContainer.parentElement) {
							existingNote = document.createElement("div");
							existingNote.setAttribute("data-aion-halfday-note", "1");
							existingNote.style.cssText = "padding:8px 10px;border-radius:8px;background:#eff6ff;border:1px solid #bfdbfe;color:#1e40af;font-size:11px;line-height:1.35;margin-top:4px;";
							hdContainer.parentElement.insertBefore(existingNote, hdContainer.nextSibling);
						}
						if (existingNote) {
							existingNote.style.display = "block";
							existingNote.textContent = isSingleDay
								? "Applies 0.5 day leave for this date (covers either half of your shift)."
								: "Pick which 1 day in this range is 0.5 day (all other days remain full days).";
						}
					}
				}
			}
		}
	}

	function polishNotifications() {
		if (!isNotificationsRoute()) return;
		var ion = getVisibleIonContent("Mark all as read") || getVisibleIonContent("Unread") || getVisibleIonContent();
		if (!ion) return;
		var bar = ion.querySelector("[data-aion-notif-bar='1']");
		var container = ion.querySelector(".p-4");
		if (container && !bar) {
			bar = document.createElement("div");
			bar.setAttribute("data-aion-notif-bar", "1");
			bar.style.cssText = "display:flex;gap:6px;padding:0 0 10px 0;";
			bar.innerHTML = '<button type="button" data-nf="all" style="padding:5px 12px;border-radius:9999px;font-size:11px;font-weight:600;border:none;background:#0f172a;color:#fff;cursor:pointer;">All</button><button type="button" data-nf="unread" style="padding:5px 12px;border-radius:9999px;font-size:11px;font-weight:600;border:1px solid #cbd5e1;background:#fff;color:#475569;cursor:pointer;">Unread</button>';
			container.insertBefore(bar, container.firstChild);
			bar.onclick = function (e) {
				var btn = e.target.closest("[data-nf]");
				if (!btn) return;
				notifFilter = btn.getAttribute("data-nf");
				bar.querySelectorAll("button").forEach(function (b) {
					var on = b.getAttribute("data-nf") === notifFilter;
					b.style.background = on ? "#0f172a" : "#ffffff";
					b.style.color = on ? "#ffffff" : "#475569";
					b.style.border = on ? "none" : "1px solid #cbd5e1";
				});
				filterNotificationRows(ion);
			};
		}
		filterNotificationRows(ion);
	}

	function extractNotifInitials(text) {
		var words = (text || "").trim().split(/\s+/).filter(function (w) {
			return /^[A-Za-z]/.test(w);
		});
		if (!words.length) return "N";
		if (words.length === 1) return words[0].slice(0, 1).toUpperCase();
		return (words[0][0] + words[1][0]).toUpperCase();
	}

	function filterNotificationRows(ion) {
		var seenKeys = {};
		var rows = ion.querySelectorAll("a[href*='/hrms/'], .border-b");
		rows.forEach(function (row) {
			if (row.closest("[data-aion-notif-bar]")) return;
			var t = (row.textContent || "").replace(/\s+/g, " ").trim();
			if (!t || t.indexOf("Mark all as read") !== -1) return;

			// Render initials avatar if circle is blank
			var av = row.querySelector(".rounded-full");
			if (av && !av.querySelector("img") && (av.textContent || "").trim() === "") {
				av.textContent = extractNotifInitials(t);
				av.style.background = "#eff6ff";
				av.style.color = "#1d4ed8";
				av.style.fontWeight = "700";
				av.style.fontSize = "11px";
				av.style.display = "inline-flex";
				av.style.alignItems = "center";
				av.style.justifyContent = "center";
			}

			var normKey = t.replace(/\b(\d+\s*(sec|min|hr|h|m|d|w|mo|y)s?\s*ago|just now)\b/gi, "").trim();
			var cls = row.className || "";
			var isUnread = cls.indexOf("before:bg-blue-500") !== -1 || Boolean(row.querySelector(".bg-blue-500, .bg-red-500, .bg-blue-600"));
			var isDup = Boolean(seenKeys[normKey]);
			seenKeys[normKey] = true;
			if (isDup || (notifFilter === "unread" && !isUnread)) {
				row.style.display = "none";
			} else {
				row.style.display = "";
			}
		});
	}

	function loadEmpInfoForProfile(cb) {
		if (cachedEmpInfo) { cb(cachedEmpInfo); return; }
		try {
			var cookieMatch = document.cookie.match(/(?:^|; )user_id=([^;]*)/);
			var cookieUser = cookieMatch ? decodeURIComponent(cookieMatch[1]) : "";
			var c = localStorage.getItem("hrms:employee");
			if (c) {
				var p = JSON.parse(c);
				if (p && p.name && (!cookieUser || !p.user_id || p.user_id === cookieUser)) {
					cachedEmpInfo = p;
					cb(p);
					return;
				}
			}
		} catch (e) { }
		if (empInfoPending) return;
		empInfoPending = true;
		fetch("/api/method/hrms.api.get_current_employee_info", {
			method: "POST",
			headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": getCsrf() },
		})
			.then(function (r) { return r.json(); })
			.then(function (res) {
				empInfoPending = false;
				if (res && res.message) { cachedEmpInfo = res.message; cb(cachedEmpInfo); }
			})
			.catch(function () { empInfoPending = false; });
	}

	function polishProfile() {
		if (!isProfileRoute()) return;
		var ion = getVisibleIonContent("Log Out") || getVisibleIonContent();
		if (!ion || ion.querySelector("[data-aion-profile-card='1']")) return;

		loadEmpInfoForProfile(function (emp) {
			if (!isProfileRoute()) return;
			var curIon = getVisibleIonContent("Log Out") || getVisibleIonContent();
			if (!curIon || curIon.querySelector("[data-aion-profile-card='1']")) return;

			var avatarEl = curIon.querySelector(".h-24.w-24.rounded-full, .rounded-full");
			if (!avatarEl || !avatarEl.parentElement) return;
			var nameBox = avatarEl.nextElementSibling;
			avatarEl.style.display = "none";
			if (nameBox) {
				var nbTxt = nameBox.textContent || "";
				if (nbTxt.indexOf("Employee Details") === -1 && nbTxt.indexOf("Log Out") === -1 && nbTxt.indexOf("Settings") === -1) {
					nameBox.style.display = "none";
				}
			}

			var initials = (emp.employee_name || "E").trim().split(/\s+/).map(function (w) { return w[0] || ""; }).slice(0, 2).join("").toUpperCase();
			var card = document.createElement("div");
			card.setAttribute("data-aion-profile-card", "1");
			card.style.cssText = "margin:0 0 12px 0;padding:14px;border-radius:14px;background:#ffffff;border:1px solid #e2e8f0;box-shadow:0 1px 3px rgba(15,23,42,0.04);display:flex;align-items:center;gap:12px;width:100%;box-sizing:border-box;";
			card.innerHTML = [
				'<div style="width:48px;height:48px;border-radius:9999px;background:#eff6ff;border:1px solid #bfdbfe;display:flex;align-items:center;justify-content:center;font-size:16px;font-weight:700;color:#1d4ed8;flex-shrink:0;">' + escapeHtml(initials) + '</div>',
				'<div style="min-width:0;flex:1;">',
				'  <div style="font-size:15px;font-weight:700;color:#0f172a;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + escapeHtml(emp.employee_name || "") + '</div>',
				'  <div style="font-size:12px;color:#475569;margin-top:2px;">' + escapeHtml(emp.designation || "Employee") + ' · ' + escapeHtml(emp.name || "") + '</div>',
				emp.reports_to ? '<div data-aion-reports-to="1" style="font-size:11px;color:#64748b;margin-top:2px;">Reports to: ' + escapeHtml(emp.reports_to_name || emp.reports_to) + '</div>' : '',
				'</div>',
			].join("\n");
			avatarEl.parentElement.insertBefore(card, avatarEl);

			if (emp.reports_to && !emp.reports_to_name) {
				fetch("/api/method/hrms.api.get_reports_to_employee_name", {
					method: "POST",
					headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": getCsrf() },
					body: JSON.stringify({ employee: emp.reports_to }),
				})
					.then(function (r) { return r.ok ? r.json() : null; })
					.then(function (res) {
						if (res && res.message) {
							emp.reports_to_name = res.message;
							var rtEl = card.querySelector("[data-aion-reports-to='1']");
							if (rtEl) rtEl.textContent = "Reports to: " + res.message;
						}
					})
					.catch(function () { });
			}
		});
	}

	// =========================================================================
	// 9. SCHEDULER, POPSTATE FOR DIALOGS & 30s VISIBILITY-AWARE POLLING
	// =========================================================================
	window.addEventListener("popstate", function () {
		["aion-att-day-dialog", "aion-reject-reason-dialog"].forEach(function (id) {
			var dlg = document.getElementById(id);
			if (dlg && dlg.open) dlg.close();
		});
	});

	document.addEventListener("visibilitychange", function () {
		if (!document.hidden) {
			checkSyncStamp(false);
		}
	});

	function ensureMyLeavesLoaded() {
		if (myLeavesFetchStarted || Object.keys(leaveAppliedByName).length > 0) return;
		var empId = null;
		try {
			var empRaw = localStorage.getItem("hrms:employee");
			var empObj = empRaw ? JSON.parse(empRaw) : null;
			empId = (empObj && empObj.name) || null;
		} catch (e) { }
		if (!empId) return;
		myLeavesFetchStarted = true;
		fetch("/api/method/hrms.api.get_leave_applications", {
			method: "POST",
			headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": getCsrf() },
			body: JSON.stringify({ employee: empId, limit: 100 }),
		})
			.then(function (r) { return r.ok ? r.json() : null; })
			.then(function (data) {
				if (data && Array.isArray(data.message)) ingestLeaveApplications(data.message);
			})
			.catch(function () { });
	}

	function polishLeaveRequestItems() {
		if (!isHomeRoute() && !isLeavesDashboardRoute() && !isLeaveListRoute()) return;
		var ion = getVisibleIonContent();
		if (!ion) return;
		var blocks = ion.querySelectorAll(".flex.flex-col.items-start");
		var needFetch = false;
		blocks.forEach(function (blk) {
			if (blk.closest("[data-pwa-team-requests]") || blk.closest("[data-pwa-att]") || blk.querySelector("[data-aion-applied-date='1']")) return;
			if (!blk.children || blk.children.length < 2) return;
			var subEl = blk.children[1];
			var subTxt = (subEl.textContent || "").replace(/\s+/g, " ").trim();
			if (subTxt.indexOf("·") === -1 || !/\d+(?:\.\d+)?\s*d\b/i.test(subTxt)) return;

			var appliedLabel = "";
			var link = blk.closest("a[href*='/hrms/leave-applications/']");
			if (link) {
				var hrefParts = (link.getAttribute("href") || "").split("/");
				var docName = decodeURIComponent(hrefParts[hrefParts.length - 1] || "");
				if (docName && leaveAppliedByName[docName]) appliedLabel = leaveAppliedByName[docName];
			}
			if (!appliedLabel) {
				var leaveType = (blk.children[0].textContent || "").replace(/\s+/g, " ").trim();
				var dotIdx = subTxt.lastIndexOf("·");
				var datesPart = dotIdx !== -1 ? subTxt.slice(0, dotIdx).trim() : "";
				var daysPart = dotIdx !== -1 ? subTxt.slice(dotIdx + 1).trim() : "";
				var daysNum = parseFloat(daysPart);
				if (leaveType && datesPart && !isNaN(daysNum)) {
					appliedLabel = leaveAppliedBySig[normalizeLeaveSig(leaveType, datesPart, daysNum)] || "";
				}
			}
			if (!appliedLabel) {
				needFetch = true;
				return;
			}
			var div = document.createElement("div");
			div.setAttribute("data-aion-applied-date", "1");
			div.style.cssText = "font-size:11px;color:#64748b;line-height:1.2;";
			div.textContent = "Applied on: " + appliedLabel;
			blk.appendChild(div);
		});
		if (needFetch) ensureMyLeavesLoaded();
	}

	var scanQueued = false;
	function runAllPolishes() {
		scanQueued = false;
		applyAionionBranding();
		handleInstallPromptDismissal();
		if (isLoginRoute()) {
			cachedEmpInfo = null;
			teamReqData = null;
			attCycleData = null;
			checkinHistoryDays = [];
			checkinHistoryLoadedOnce = false;
			myRejectionReasons = {};
			myRejectionReasonsLoaded = false;
			hasNewUpdates = false;
			latestSummary = null;
			currentStamp = null;
			return;
		}

		ensureHeaderSyncButton();
		polishQuickLinks();
		syncHomeCheckinCard();
		if (isHomeRoute()) {
			document.querySelectorAll("ion-content").forEach(function (el) {
				if (el.querySelector("#open-checkin-modal") || (el.textContent || "").indexOf("Quick Links") !== -1) {
					var strayAtt = el.querySelector("[data-pwa-att='1']");
					if (strayAtt) strayAtt.remove();
				}
			});
		}
		renderTeamRequestsPanel();
		renderCheckinHistoryGrouped();
		renderAttendanceEnhancement();
		applySalaryPrivacy();
		polishLeavesEmptyState();
		polishLeaveRequestItems();
		polishForms();
		hideShiftFilterInHistory();
		polishRequestDetailModal();
		polishNotifications();
		polishProfile();

		// Clean up floating detail-route salary eye button when leaving detail route
		var fixedEye = document.querySelector("[data-aion-salary-detail-eye='1']");
		if (fixedEye && !isSalaryDetailRoute()) {
			fixedEye.remove();
		}
	}

	function scheduleScan() {
		if (scanQueued) return;
		scanQueued = true;
		requestAnimationFrame(runAllPolishes);
	}

	var mo = new MutationObserver(function (mutations) {
		for (var i = 0; i < mutations.length; i++) {
			var tgt = mutations[i].target;
			if (tgt && tgt.closest && (
				tgt.closest("[data-pwa-enhanced]") ||
				tgt.closest("[data-pwa-team-requests]") ||
				tgt.closest("[data-pwa-checkin-history]") ||
				tgt.closest("[data-pwa-att]") ||
				tgt.closest("#aion-att-day-dialog") ||
				tgt.closest("#aion-grace-info-dialog") ||
				tgt.closest("#aion-reject-reason-dialog") ||
				tgt.closest("[data-aion-rej-box]") ||
				tgt.closest("#team-attendance-page-container")
			)) {
				continue;
			}
			scheduleScan();
			break;
		}
	});
	mo.observe(document.body, { subtree: true, childList: true, characterData: true });

	function ensureMyRejectionReasonsLoaded(force) {
		if (isLoginRoute()) return;
		if (myRejectionReasonsLoading) return;
		if (myRejectionReasonsLoaded && !force) return;
		myRejectionReasonsLoading = true;
		fetch("/api/method/hrms_custom.api.pwa_sync.get_my_rejection_reasons", {
			method: "POST",
			headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": getCsrf() },
		})
			.then(function (r) { return r.ok ? r.json() : null; })
			.then(function (res) {
				myRejectionReasonsLoading = false;
				myRejectionReasonsLoaded = true;
				var msg = res && res.message;
				if (msg && msg.by_docname) {
					myRejectionReasons = msg.by_docname;
					polishRequestDetailModal();
				}
			})
			.catch(function () {
				myRejectionReasonsLoading = false;
			});
	}

	function polishRequestDetailModal() {
		var modals = document.querySelectorAll("ion-modal");
		if (!modals || !modals.length) return;
		modals.forEach(function (modal) {
			var txt = modal.textContent || "";
			if (txt.indexOf("Attendance Request") === -1 && txt.indexOf("Leave Request") === -1 && txt.indexOf("Leave Application") === -1) {
				return;
			}
			var idMatch = txt.match(/\b(HR-ARQ-[A-Za-z0-9-]+|HR-LAP-[A-Za-z0-9-]+|HR-CMP-[A-Za-z0-9-]+)\b/);
			if (!idMatch) return;
			var docId = idMatch[1];
			if (!myRejectionReasonsLoaded) {
				ensureMyRejectionReasonsLoaded(false);
				return;
			}
			var reasonText = myRejectionReasons[docId];
			var existing = modal.querySelector("[data-aion-rej-box='1']");
			if (!reasonText) {
				if (existing) existing.remove();
				return;
			}
			if (existing && existing.getAttribute("data-doc-id") === docId) return;

			var rows = modal.querySelectorAll("div, span");
			var anchorEl = null;
			for (var i = 0; i < rows.length; i++) {
				if ((rows[i].textContent || "").trim() === docId) {
					anchorEl = rows[i].closest(".flex.flex-col.gap-4, .flex.flex-col.gap-3, .flex.flex-col.w-full") || (rows[i].parentElement && rows[i].parentElement.parentElement);
					break;
				}
			}
			if (!anchorEl) return;
			if (!existing) {
				existing = document.createElement("div");
				existing.setAttribute("data-aion-rej-box", "1");
				existing.style.cssText = "margin-top:8px;padding:10px 12px;border-radius:10px;background:#fef2f2;border:1px solid #fecaca;font-size:12px;line-height:1.4;color:#991b1b;width:100%;box-sizing:border-box;";
				anchorEl.appendChild(existing);
			}
			existing.setAttribute("data-doc-id", docId);
			existing.innerHTML = '<div style="font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:0.03em;color:#b91c1c;margin-bottom:3px;">Rejection Reason</div><div style="white-space:normal;word-break:break-word;">' + escapeHtml(reasonText) + '</div>';
		});
	}

	window.addEventListener("aionion:manager-ready", scheduleScan);
	window.addEventListener("hrms:refresh-data", function () {
		checkinHistoryLoadedOnce = false;
		myRejectionReasonsLoaded = false;
		ensureMyRejectionReasonsLoaded(true);
		if (isCheckinHistoryRoute()) loadCheckinHistoryGrouped(false);
		scheduleScan();
	});

	scheduleScan();
	checkSyncStamp(false);
	pollTimer = setInterval(function () {
		if (!document.hidden) checkSyncStamp(false);
	}, 30000);
})();
