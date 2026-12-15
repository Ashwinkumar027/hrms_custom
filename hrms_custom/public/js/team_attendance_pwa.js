// My Team (Team Attendance + Leave Balances + Reporting Tree) PWA Extension
(function () {
	var isManager = null;
	var isManagerCheckPending = false;
	var activeDate = null; // YYYY-MM-DD
	var activeTab = "attendance"; // "attendance" | "tree"
	var activeFilter = "ALL"; // "ALL" | "Not Yet In" | "Late In" | "On Time" | "On Leave / WFH" | "Absent"
	var activeScope = "all"; // "all" | "direct" | "indirect"
	var searchQuery = "";
	var expandedManagers = {};
	var expandAllFlag = false;

	var attendanceData = null;
	var treeData = null;
	var isLoading = false;
	var isTreeLoading = false;
	var loadError = null;
	var treeError = null;

	function escapeHtml(val) {
		if (val === null || val === undefined) return "";
		return String(val)
			.replace(/&/g, "&amp;")
			.replace(/</g, "&lt;")
			.replace(/>/g, "&gt;")
			.replace(/"/g, "&quot;")
			.replace(/'/g, "&#39;");
	}

	function formatDate(d) {
		var year = d.getFullYear();
		var month = ("0" + (d.getMonth() + 1)).slice(-2);
		var day = ("0" + d.getDate()).slice(-2);
		return year + "-" + month + "-" + day;
	}

	function shiftYmd(dateStr, deltaDays) {
		var parts = dateStr.split("-");
		var d = new Date(parseInt(parts[0], 10), parseInt(parts[1], 10) - 1, parseInt(parts[2], 10));
		d.setDate(d.getDate() + deltaDays);
		return formatDate(d);
	}

	function formatDisplayDate(dateStr) {
		if (!dateStr) return "";
		var parts = dateStr.split("-");
		var year = parseInt(parts[0], 10);
		var month = parseInt(parts[1], 10) - 1;
		var day = parseInt(parts[2], 10);
		var d = new Date(year, month, day);
		var days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
		var months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
		return days[d.getDay()] + ", " + day + " " + months[month] + " " + year;
	}

	var todayStr = formatDate(new Date());
	activeDate = todayStr;

	function getCsrf() {
		return window.csrf_token || (window.frappe && window.frappe.csrf_token) || "";
	}

	function isGuestOrLogin() {
		if (window.location && window.location.pathname && window.location.pathname.indexOf("/hrms/login") !== -1) return true;
		var m = document.cookie.match(/(?:^|; )user_id=([^;]*)/);
		var u = m ? decodeURIComponent(m[1]) : "";
		return !u || u === "Guest";
	}

	function checkManagerStatus(callback) {
		if (isGuestOrLogin()) {
			isManager = null;
			window.aionionIsTeamManager = false;
			return;
		}
		if (isManager !== null) {
			window.aionionIsTeamManager = isManager;
			if (callback) callback(isManager);
			return;
		}
		if (isManagerCheckPending) return;
		isManagerCheckPending = true;

		fetch("/api/method/hrms_custom.api.team_attendance.is_team_manager", {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-Frappe-CSRF-Token": getCsrf(),
			},
		})
			.then(function (res) {
				if (!res.ok) throw new Error("HTTP " + res.status);
				return res.json();
			})
			.then(function (data) {
				isManagerCheckPending = false;
				if (data && (data.exc || data.exc_type)) return;
				isManager = Boolean(data && data.message);
				window.aionionIsTeamManager = isManager;
				window.dispatchEvent(new Event("aionion:manager-ready"));
				if (callback) callback(isManager);
				if (isManager) {
					ensureQuickLink();
				}
			})
			.catch(function () {
				isManagerCheckPending = false;
			});
	}

	var attFetchSeq = 0;
	var treeFetchSeq = 0;

	function fetchAttendanceData(dateStr, callback) {
		var mySeq = ++attFetchSeq;
		isLoading = true;
		loadError = null;
		renderPageContent();

		fetch("/api/method/hrms_custom.api.team_attendance.get_team_attendance_status", {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-Frappe-CSRF-Token": getCsrf(),
			},
			body: JSON.stringify({ date: dateStr }),
		})
			.then(function (res) { return res.json(); })
			.then(function (data) {
				if (mySeq !== attFetchSeq) return;
				isLoading = false;
				if (data && data.message) {
					attendanceData = data.message;
					loadError = null;
				} else {
					loadError = "Failed to load My Team attendance.";
				}
				renderPageContent();
				if (callback) callback();
			})
			.catch(function () {
				if (mySeq !== attFetchSeq) return;
				isLoading = false;
				loadError = "Failed to connect to server.";
				renderPageContent();
			});
	}

	function fetchTreeData(dateStr) {
		var mySeq = ++treeFetchSeq;
		isTreeLoading = true;
		treeError = null;
		renderPageContent();

		fetch("/api/method/hrms_custom.api.team_attendance.get_my_reporting_tree", {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-Frappe-CSRF-Token": getCsrf(),
			},
			body: JSON.stringify({ date: dateStr }),
		})
			.then(function (res) { return res.json(); })
			.then(function (data) {
				if (mySeq !== treeFetchSeq) return;
				isTreeLoading = false;
				if (data && data.message) {
					treeData = data.message;
					treeError = null;
				} else {
					treeError = "Failed to load reporting tree.";
				}
				renderPageContent();
			})
			.catch(function () {
				if (mySeq !== treeFetchSeq) return;
				isTreeLoading = false;
				treeError = "Failed to connect to server.";
				renderPageContent();
			});
	}

	function ensureQuickLink() {
		if (!isManager) return;
		var p = (window.location && window.location.pathname) || "";
		var isHome = (p === "/hrms" || p === "/hrms/" || p === "/hrms/home" || p.indexOf("/hrms/dashboard/home") !== -1);
		if (!isHome) return;
		var existing = document.getElementById("quick-link-team-attendance");
		if (existing) return;

		var headers = document.querySelectorAll("div, h2, h3, span");
		var quickLinksHeader = null;
		for (var i = 0; i < headers.length; i++) {
			if ((headers[i].textContent || "").trim() === "Quick Links") {
				quickLinksHeader = headers[i];
				break;
			}
		}

		var quickLinksBox = null;
		if (quickLinksHeader) {
			var nextEl = quickLinksHeader.nextElementSibling;
			if (nextEl && nextEl.classList.contains("bg-white")) {
				quickLinksBox = nextEl;
			} else if (quickLinksHeader.parentElement) {
				quickLinksBox = quickLinksHeader.parentElement.querySelector(".bg-white.rounded") || nextEl;
			}
		}

		if (!quickLinksBox) {
			var siblingLink = document.querySelector("#quick-link-compensatory-leave") || document.querySelector('a[href*="attendance-requests"]');
			if (siblingLink && siblingLink.parentElement) {
				quickLinksBox = siblingLink.parentElement;
			}
		}

		if (!quickLinksBox) return;

		var item = document.createElement("div");
		item.id = "quick-link-team-attendance";
		item.className = "flex flex-row flex-start p-4 items-center justify-between border-b cursor-pointer transition-colors hover:bg-gray-50 active:bg-gray-100";
		item.style.touchAction = "manipulation";

		item.innerHTML = [
			'<div class="flex flex-row items-center gap-3 grow pointer-events-none">',
			'  <span class="aion-ql-icon aion-ql-blue">',
			'    <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">',
			'      <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />',
			'      <circle cx="9" cy="8" r="4" />',
			'      <path d="M22 21v-2a4 4 0 0 0-3-3.87" />',
			'      <path d="M16 3.13a4 4 0 0 1 0 7.75" />',
			'    </svg>',
			'  </span>',
			'  <div class="text-base font-normal text-gray-800">My Team</div>',
			'</div>',
			'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-5 w-5 text-gray-500 pointer-events-none">',
			'  <polyline points="9 18 15 12 9 6"></polyline>',
			'</svg>',
		].join("\n");

		item.addEventListener("click", function (e) {
			e.preventDefault();
			e.stopPropagation();
			openTeamAttendancePage();
		});

		if (quickLinksBox.firstChild) {
			quickLinksBox.insertBefore(item, quickLinksBox.firstChild);
		} else {
			quickLinksBox.appendChild(item);
		}
	}

	function getStatusBadgeStyle(category) {
		if (category === "On Time") return "background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;";
		if (category === "Late In") return "background:#fff1f2;color:#be123c;border:1px solid #fecdd3;";
		if (category === "Not Yet In") return "background:#fffbeb;color:#b45309;border:1px solid #fde68a;";
		if (category === "On Leave / WFH") return "background:#eef2ff;color:#4338ca;border:1px solid #c7d2fe;";
		if (category === "Absent") return "background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;";
		return "background:#f8fafc;color:#475569;border:1px solid #e2e8f0;";
	}

	function getDotColor(category) {
		if (category === "On Time") return "#10b981";
		if (category === "Late In") return "#f43f5e";
		if (category === "Not Yet In") return "#f59e0b";
		if (category === "On Leave / WFH") return "#6366f1";
		if (category === "Absent") return "#dc2626";
		return "#94a3b8";
	}

	function getInitials(name) {
		return (name || "E")
			.trim()
			.split(/\s+/)
			.map(function (n) { return n[0] || ""; })
			.slice(0, 2)
			.join("")
			.toUpperCase() || "E";
	}

	function renderMemberListHtml() {
		var allEmployees = (attendanceData && attendanceData.employees) || [];
		var q = (searchQuery || "").trim().toLowerCase();

		var filtered = allEmployees.filter(function (e) {
			if (activeScope !== "all" && e.reporting_level !== activeScope) return false;
			if (activeFilter !== "ALL" && e.category !== activeFilter) return false;
			if (q) {
				var nm = (e.employee_name || "").toLowerCase();
				var id = (e.employee || "").toLowerCase();
				if (nm.indexOf(q) === -1 && id.indexOf(q) === -1) return false;
			}
			return true;
		});

		if (isLoading) {
			return [
				'<div style="display:flex;flex-direction:column;gap:8px;padding-top:4px;">',
				'  <div class="aion-skeleton" style="height:62px;border-radius:12px;"></div>',
				'  <div class="aion-skeleton" style="height:62px;border-radius:12px;"></div>',
				'  <div class="aion-skeleton" style="height:62px;border-radius:12px;"></div>',
				'</div>',
			].join("\n");
		}
		if (loadError) {
			return [
				'<div style="padding:24px 16px;background:#fff;border-radius:12px;border:1px solid #fecaca;text-align:center;">',
				'  <p style="font-size:13px;color:#dc2626;font-weight:500;margin-bottom:10px;">' + escapeHtml(loadError) + '</p>',
				'  <button id="team-att-retry-btn" style="padding:8px 16px;background:#111827;color:#fff;font-size:12px;font-weight:600;border-radius:8px;border:none;cursor:pointer;">Retry</button>',
				'</div>',
			].join("\n");
		}
		if (!filtered.length) {
			var hasFilter = (activeFilter !== "ALL") || (activeScope !== "all") || Boolean((searchQuery || "").trim());
			var emptyTitle = hasFilter ? "No team members match" : "No active check-ins for this day";
			var emptySub = hasFilter ? "Try clearing filters or search terms." : "Weekly off, holiday, or no scheduled shifts.";
			return [
				'<div style="padding:28px 16px;background:#fff;border-radius:12px;border:1px solid #e2e8f0;text-align:center;">',
				'  <div style="font-size:13px;font-weight:600;color:#1e293b;margin-bottom:4px;">' + emptyTitle + '</div>',
				'  <div style="font-size:12px;color:#64748b;">' + emptySub + '</div>',
				'</div>',
			].join("\n");
		}

		var rows = ['<div style="display:flex;flex-direction:column;gap:8px;">'];
		for (var i = 0; i < filtered.length; i++) {
			var emp = filtered[i];
			var initials = getInitials(emp.employee_name);
			var levelLabel = emp.reporting_level === "direct" ? "Direct" : "Indirect";
			var subDetail = emp.time_detail ? (emp.employee + " · " + emp.time_detail) : emp.employee;
			var badgeTxt = emp.status_badge || emp.category;
			var avatarHtml = emp.image
				? '<img src="' + escapeHtml(emp.image) + '" alt="" style="width:36px;height:36px;border-radius:9999px;object-fit:cover;border:1px solid #e2e8f0;flex-shrink:0;" />'
				: '<div style="width:36px;height:36px;border-radius:9999px;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;flex-shrink:0;' + getStatusBadgeStyle(emp.category) + '">' + escapeHtml(initials) + '</div>';

			rows.push([
				'<div data-team-member="' + escapeHtml(emp.employee) + '" class="aion-tap" style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:11px 12px;background:#ffffff;border-radius:12px;border:1px solid #e2e8f0;cursor:pointer;">',
				'  <div style="display:flex;align-items:center;gap:10px;min-width:0;flex:1;">',
				avatarHtml,
				'    <div style="min-width:0;flex:1;">',
				'      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">',
				'        <span style="font-size:13px;font-weight:600;color:#0f172a;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + escapeHtml(emp.employee_name) + '</span>',
				'        <span style="padding:1px 6px;border-radius:6px;background:#f1f5f9;color:#475569;font-size:10px;font-weight:600;">' + levelLabel + '</span>',
				'      </div>',
				'      <div style="font-size:11px;color:#64748b;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:2px;">' + escapeHtml(subDetail) + '</div>',
				'    </div>',
				'  </div>',
				'  <span style="padding:3px 9px;border-radius:9999px;font-size:11px;font-weight:600;white-space:nowrap;flex-shrink:0;' + getStatusBadgeStyle(emp.category) + '">' + escapeHtml(badgeTxt) + '</span>',
				'</div>',
			].join("\n"));
		}
		rows.push("</div>");
		return rows.join("\n");
	}

	function renderTreeNodesHtml() {
		if (isTreeLoading) {
			return [
				'<div style="display:flex;flex-direction:column;gap:8px;padding-top:4px;">',
				'  <div class="aion-skeleton" style="height:56px;border-radius:12px;"></div>',
				'  <div class="aion-skeleton" style="height:56px;border-radius:12px;"></div>',
				'</div>',
			].join("\n");
		}
		if (treeError || !treeData) {
			return '<div style="padding:20px;background:#fff;border-radius:12px;border:1px solid #e2e8f0;text-align:center;font-size:12px;color:#dc2626;">' + escapeHtml(treeError || "Unable to load tree.") + '</div>';
		}

		var nodes = treeData.nodes || [];
		var q = (searchQuery || "").trim().toLowerCase();
		var mgr = treeData.manager || {};
		var byParent = {};
		for (var i = 0; i < nodes.length; i++) {
			var p = nodes[i].reports_to || mgr.employee;
			if (!byParent[p]) byParent[p] = [];
			byParent[p].push(nodes[i]);
		}

		function nodeMatches(n) {
			if (!q) return true;
			if ((n.employee_name || "").toLowerCase().indexOf(q) !== -1 || (n.employee || "").toLowerCase().indexOf(q) !== -1) return true;
			var kids = byParent[n.employee] || [];
			for (var k = 0; k < kids.length; k++) {
				if (nodeMatches(kids[k])) return true;
			}
			return false;
		}

		function renderSubtree(parentId, depth) {
			var list = (byParent[parentId] || []).filter(nodeMatches);
			if (!list.length) return "";
			var borderCol = depth === 1 ? "#cbd5e1" : "#93c5fd";
			var out = ['<div style="padding-left:12px;margin-left:6px;border-left:2px solid ' + borderCol + ';display:flex;flex-direction:column;gap:8px;">'];
			for (var idx = 0; idx < list.length; idx++) {
				var n = list[idx];
				var kids = byParent[n.employee] || [];
				var isExpanded = expandAllFlag || Boolean(expandedManagers[n.employee]) || Boolean(q);
				var roleLine = (n.designation ? escapeHtml(n.designation) + " · " : "") + (n.level === "direct" ? "Direct" : "Indirect");
				var dotCol = getDotColor(n.category);
				var toggleBtn = kids.length
					? '<button type="button" data-tree-toggle="' + escapeHtml(n.employee) + '" style="padding:3px 8px;border-radius:9999px;background:#f1f5f9;border:1px solid #e2e8f0;color:#334155;font-size:10px;font-weight:600;cursor:pointer;white-space:nowrap;">' + (isExpanded ? "▾ " : "▸ ") + n.total_subordinates_count + ' reports</button>'
					: '<span style="padding:2px 8px;border-radius:9999px;font-size:10px;font-weight:600;white-space:nowrap;' + getStatusBadgeStyle(n.category) + '">' + escapeHtml(n.status_badge || n.category) + '</span>';

				out.push([
					'<div style="display:flex;flex-direction:column;gap:6px;">',
					'  <div style="padding:10px 12px;background:#fff;border-radius:12px;border:1px solid #e2e8f0;display:flex;align-items:center;justify-content:space-between;gap:8px;">',
					'    <div data-team-member="' + escapeHtml(n.employee) + '" style="display:flex;align-items:center;gap:8px;min-width:0;flex:1;cursor:pointer;">',
					'      <span style="width:8px;height:8px;border-radius:9999px;background:' + dotCol + ';flex-shrink:0;"></span>',
					'      <div style="min-width:0;flex:1;">',
					'        <div style="font-size:13px;font-weight:600;color:#0f172a;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + escapeHtml(n.employee_name) + '</div>',
					'        <div style="font-size:11px;color:#64748b;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + roleLine + ' · ' + escapeHtml(n.employee) + '</div>',
					'      </div>',
					'    </div>',
					'    ' + toggleBtn,
					'  </div>',
					isExpanded && kids.length ? renderSubtree(n.employee, depth + 1) : '',
					'</div>',
				].join("\n"));
			}
			out.push("</div>");
			return out.join("\n");
		}

		return [
			'<div style="display:flex;flex-direction:column;gap:10px;">',
			'  <div style="display:flex;align-items:center;justify-content:space-between;padding:10px 12px;background:#eff6ff;border:1px solid #bfdbfe;border-radius:12px;">',
			'    <div>',
			'      <div style="font-size:13px;font-weight:700;color:#0f172a;">' + escapeHtml(mgr.employee_name || "You") + ' (Root)</div>',
			'      <div style="font-size:11px;color:#475569;">' + (treeData.direct_count || 0) + ' Direct · ' + (treeData.indirect_count || 0) + ' Indirect</div>',
			'    </div>',
			'    <button type="button" id="my-team-expand-all" style="padding:4px 10px;border-radius:9999px;background:#ffffff;border:1px solid #bfdbfe;color:#1d4ed8;font-size:11px;font-weight:600;cursor:pointer;">' + (expandAllFlag ? "Collapse All" : "Expand All") + '</button>',
			'  </div>',
			'  ' + (mgr.employee ? renderSubtree(mgr.employee, 1) : ""),
			'</div>',
		].join("\n");
	}

	function getOrCreatePage() {
		var page = document.getElementById("team-attendance-page-container");
		if (!page) {
			page = document.createElement("div");
			page.id = "team-attendance-page-container";
			page.style.cssText = "position:fixed;inset:0;z-index:99999;background:#f8fafc;overflow-y:auto;-webkit-overflow-scrolling:touch;display:none;flex-direction:column;align-items:center;pointer-events:auto;";
			document.body.appendChild(page);

			page.addEventListener("input", function (e) {
				if (e.target && e.target.id === "my-team-search-input") {
					searchQuery = e.target.value || "";
					var container = document.getElementById("my-team-list-region");
					if (container) {
						container.innerHTML = activeTab === "tree" ? renderTreeNodesHtml() : renderMemberListHtml();
					}
					var countLabel = document.getElementById("my-team-section-count");
					if (countLabel && activeTab === "attendance") {
						var itemsCount = container ? container.querySelectorAll("[data-team-member]").length : 0;
						countLabel.textContent = (activeFilter === "ALL" ? "TEAM" : activeFilter.toUpperCase()) + " (" + itemsCount + ")";
					}
				}
			});

			page.addEventListener("click", function (e) {
				var t = e.target;
				if (!t || !t.closest) return;

				if (t.closest("#team-att-back-btn")) {
					e.preventDefault(); e.stopPropagation();
					closeTeamAttendancePage();
					return;
				}
				if (t.closest("#team-att-prev-day")) {
					e.preventDefault(); e.stopPropagation();
					activeDate = shiftYmd(activeDate, -1);
					fetchAttendanceData(activeDate);
					if (activeTab === "tree") fetchTreeData(activeDate);
					return;
				}
				if (t.closest("#team-att-next-day")) {
					e.preventDefault(); e.stopPropagation();
					if (activeDate < todayStr) {
						activeDate = shiftYmd(activeDate, 1);
						fetchAttendanceData(activeDate);
						if (activeTab === "tree") fetchTreeData(activeDate);
					}
					return;
				}
				if (t.closest("#team-att-today-pill")) {
					e.preventDefault(); e.stopPropagation();
					activeDate = todayStr;
					fetchAttendanceData(activeDate);
					if (activeTab === "tree") fetchTreeData(activeDate);
					return;
				}
				if (t.closest("#team-att-date-trigger")) {
					e.preventDefault(); e.stopPropagation();
					openCalendarModal();
					return;
				}

				var tabBtn = t.closest("[data-myteam-tab]");
				if (tabBtn) {
					e.preventDefault(); e.stopPropagation();
					activeTab = tabBtn.getAttribute("data-myteam-tab");
					if (activeTab === "tree" && (!treeData || treeData.date !== activeDate)) {
						fetchTreeData(activeDate);
					} else {
						renderPageContent();
					}
					return;
				}

				var scopeBtn = t.closest("[data-myteam-scope]");
				if (scopeBtn) {
					e.preventDefault(); e.stopPropagation();
					var val = scopeBtn.getAttribute("data-myteam-scope");
					activeScope = (activeScope === val) ? "all" : val;
					renderPageContent();
					return;
				}

				var kpiBtn = t.closest("[data-myteam-filter]");
				if (kpiBtn) {
					e.preventDefault(); e.stopPropagation();
					var fval = kpiBtn.getAttribute("data-myteam-filter");
					activeFilter = (activeFilter === fval) ? "ALL" : fval;
					renderPageContent();
					return;
				}

				if (t.closest("#team-att-reset-filter")) {
					e.preventDefault(); e.stopPropagation();
					activeFilter = "ALL";
					activeScope = "all";
					searchQuery = "";
					renderPageContent();
					return;
				}

				if (t.closest("#team-att-retry-btn")) {
					e.preventDefault(); e.stopPropagation();
					fetchAttendanceData(activeDate);
					return;
				}

				if (t.closest("#my-team-expand-all")) {
					e.preventDefault(); e.stopPropagation();
					expandAllFlag = !expandAllFlag;
					renderPageContent();
					return;
				}

				var toggleMgrBtn = t.closest("[data-tree-toggle]");
				if (toggleMgrBtn) {
					e.preventDefault(); e.stopPropagation();
					var mgrId = toggleMgrBtn.getAttribute("data-tree-toggle");
					expandedManagers[mgrId] = !expandedManagers[mgrId];
					renderPageContent();
					return;
				}

				var memberRow = t.closest("[data-team-member]");
				if (memberRow) {
					e.preventDefault(); e.stopPropagation();
					openMemberDetailDialog(memberRow.getAttribute("data-team-member"), activeDate);
					return;
				}
			});
		}
		return page;
	}

	function openTeamAttendancePage() {
		var page = getOrCreatePage();
		page.style.display = "flex";
		document.body.style.overflow = "hidden";
		if (window.location.hash !== "#team-attendance") {
			try { window.history.pushState({ myTeam: true }, "", "#team-attendance"); } catch (e) { window.location.hash = "team-attendance"; }
		}

		if (!attendanceData || attendanceData.date !== activeDate) {
			fetchAttendanceData(activeDate);
		} else {
			renderPageContent();
		}
	}
	window.aionionOpenMyTeam = openTeamAttendancePage;

	function closeTeamAttendancePage() {
		var dlg = document.getElementById("my-team-member-dialog");
		if (dlg && dlg.open) {
			dlg.close();
			return;
		}
		var page = document.getElementById("team-attendance-page-container");
		if (page) page.style.display = "none";
		document.body.style.overflow = "";
		if (window.location.hash === "#team-attendance") {
			if (window.history.length > 1) {
				window.history.back();
			} else {
				window.location.hash = "";
			}
		}
	}

	function renderPageContent() {
		var page = document.getElementById("team-attendance-page-container");
		if (!page || page.style.display === "none") return;

		var counts = (attendanceData && attendanceData.counts) || {
			not_yet_in: 0,
			late_in: 0,
			on_time: 0,
			on_leave_wfh: 0,
			absent: 0,
			total: 0,
		};
		var directCount = (attendanceData && attendanceData.direct_count) || 0;
		var indirectCount = (attendanceData && attendanceData.indirect_count) || 0;
		var dateLabel = formatDisplayDate(activeDate);
		var isToday = activeDate === todayStr;

		var listHtml = activeTab === "tree" ? renderTreeNodesHtml() : renderMemberListHtml();
		var filteredCount = 0;
		if (attendanceData && attendanceData.employees) {
			filteredCount = attendanceData.employees.filter(function (e) {
				if (activeScope !== "all" && e.reporting_level !== activeScope) return false;
				if (activeFilter !== "ALL" && e.category !== activeFilter) return false;
				var q = (searchQuery || "").trim().toLowerCase();
				if (q && (e.employee_name || "").toLowerCase().indexOf(q) === -1 && (e.employee || "").toLowerCase().indexOf(q) === -1) return false;
				return true;
			}).length;
		}

		var html = [
			'<div style="width:100%;max-width:440px;min-height:100vh;padding:12px 14px 80px 14px;display:flex;flex-direction:column;gap:10px;box-sizing:border-box;">',
			'  <!-- Header Bar -->',
			'  <div style="display:flex;align-items:center;justify-content:space-between;padding:4px 0;">',
			'    <button id="team-att-back-btn" style="width:36px;height:36px;display:flex;align-items:center;justify-content:center;border-radius:9999px;border:none;background:transparent;color:#0f172a;cursor:pointer;">',
			'      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>',
			'    </button>',
			'    <h1 style="font-size:17px;font-weight:700;color:#0f172a;margin:0;">My Team</h1>',
			'    <button id="team-att-today-pill" style="padding:4px 10px;border-radius:9999px;font-size:11px;font-weight:600;border:none;cursor:pointer;' + (isToday ? "background:#eff6ff;color:#1d4ed8;" : "background:#111827;color:#ffffff;") + '">' + (isToday ? "Today" : "Jump Today") + '</button>',
			'  </div>',

			'  <!-- Direct vs Indirect Reporting Summary -->',
			'  <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">',
			'    <button data-myteam-scope="direct" style="padding:10px 12px;border-radius:12px;background:#ffffff;display:flex;align-items:center;justify-content:space-between;cursor:pointer;border:' + (activeScope === "direct" ? "1.5px solid #2563eb" : "1px solid #e2e8f0") + ';">',
			'      <span style="font-size:12px;color:#64748b;font-weight:500;">Direct Reports</span>',
			'      <span style="font-size:15px;font-weight:700;color:#0f172a;">' + directCount + '</span>',
			'    </button>',
			'    <button data-myteam-scope="indirect" style="padding:10px 12px;border-radius:12px;background:#ffffff;display:flex;align-items:center;justify-content:space-between;cursor:pointer;border:' + (activeScope === "indirect" ? "1.5px solid #2563eb" : "1px solid #e2e8f0") + ';">',
			'      <span style="font-size:12px;color:#64748b;font-weight:500;">Indirect Reports</span>',
			'      <span style="font-size:15px;font-weight:700;color:#0f172a;">' + indirectCount + '</span>',
			'    </button>',
			'  </div>',

			'  <!-- Segmented Tabs: Attendance | Reporting Tree -->',
			'  <div style="display:grid;grid-template-columns:1fr 1fr;padding:4px;border-radius:12px;background:#e2e8f0;">',
			'    <button data-myteam-tab="attendance" style="padding:7px 10px;border-radius:9px;font-size:12px;font-weight:600;border:none;cursor:pointer;' + (activeTab === "attendance" ? "background:#ffffff;color:#0f172a;box-shadow:0 1px 2px rgba(0,0,0,0.06);" : "background:transparent;color:#475569;") + '">Attendance</button>',
			'    <button data-myteam-tab="tree" style="padding:7px 10px;border-radius:9px;font-size:12px;font-weight:600;border:none;cursor:pointer;' + (activeTab === "tree" ? "background:#ffffff;color:#0f172a;box-shadow:0 1px 2px rgba(0,0,0,0.06);" : "background:transparent;color:#475569;") + '">Reporting Tree</button>',
			'  </div>',

			'  <!-- Quick Date Stepper -->',
			'  <div style="display:flex;align-items:center;justify-content:space-between;padding:4px 6px;background:#ffffff;border-radius:12px;border:1px solid #e2e8f0;">',
			'    <button id="team-att-prev-day" style="width:32px;height:32px;border-radius:8px;border:none;background:transparent;color:#475569;font-size:16px;cursor:pointer;">‹</button>',
			'    <button id="team-att-date-trigger" style="display:flex;align-items:center;gap:6px;padding:4px 10px;border:none;background:transparent;font-size:13px;font-weight:600;color:#0f172a;cursor:pointer;">',
			'      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>',
			'      <span>' + escapeHtml(dateLabel) + '</span>',
			'    </button>',
			'    <button id="team-att-next-day" ' + (activeDate >= todayStr ? "disabled" : "") + ' style="width:32px;height:32px;border-radius:8px;border:none;background:transparent;color:' + (activeDate >= todayStr ? "#cbd5e1" : "#475569") + ';font-size:16px;cursor:' + (activeDate >= todayStr ? "default" : "pointer") + ';">›</button>',
			'  </div>',
		];

		if (activeTab === "attendance") {
			html.push([
				'  <!-- Compact 3-Column KPI Grid -->',
				'  <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;">',
				'    <button data-myteam-filter="Not Yet In" style="padding:10px;border-radius:12px;background:#ffffff;text-align:left;cursor:pointer;border:' + (activeFilter === "Not Yet In" ? "1.5px solid #d97706" : "1px solid #e2e8f0") + ';">',
				'      <div style="font-size:18px;font-weight:700;color:#d97706;">' + counts.not_yet_in + '</div>',
				'      <div style="font-size:11px;font-weight:500;color:#64748b;margin-top:2px;">Not Yet In</div>',
				'    </button>',
				'    <button data-myteam-filter="Late In" style="padding:10px;border-radius:12px;background:#ffffff;text-align:left;cursor:pointer;border:' + (activeFilter === "Late In" ? "1.5px solid #e11d48" : "1px solid #e2e8f0") + ';">',
				'      <div style="font-size:18px;font-weight:700;color:#e11d48;">' + counts.late_in + '</div>',
				'      <div style="font-size:11px;font-weight:500;color:#64748b;margin-top:2px;">Late In</div>',
				'    </button>',
				'    <button data-myteam-filter="On Time" style="padding:10px;border-radius:12px;background:#ffffff;text-align:left;cursor:pointer;border:' + (activeFilter === "On Time" ? "1.5px solid #059669" : "1px solid #e2e8f0") + ';">',
				'      <div style="font-size:18px;font-weight:700;color:#059669;">' + counts.on_time + '</div>',
				'      <div style="font-size:11px;font-weight:500;color:#64748b;margin-top:2px;">On Time</div>',
				'    </button>',
				'  </div>',
			].join("\n"));
		}

		html.push([
			'  <!-- Search + Leave/WFH & Past Absent Chips -->',
			'  <div style="display:flex;align-items:center;gap:8px;">',
			'    <input id="my-team-search-input" type="search" value="' + escapeHtml(searchQuery) + '" placeholder="Search name or ID..." style="flex:1;padding:8px 10px;border-radius:10px;border:1px solid #cbd5e1;background:#ffffff;font-size:12px;color:#0f172a;outline:none;min-width:0;" />',
			activeTab === "attendance" ? '<button data-myteam-filter="On Leave / WFH" style="padding:7px 10px;border-radius:10px;font-size:11px;font-weight:600;cursor:pointer;white-space:nowrap;' + (activeFilter === "On Leave / WFH" ? "background:#4f46e5;color:#ffffff;border:1px solid #4f46e5;" : "background:#ffffff;color:#4338ca;border:1px solid #c7d2fe;") + '">Leave/WFH (' + counts.on_leave_wfh + ')</button>' : '',
			(activeTab === "attendance" && !isToday && counts.absent > 0) ? '<button data-myteam-filter="Absent" style="padding:7px 10px;border-radius:10px;font-size:11px;font-weight:600;cursor:pointer;white-space:nowrap;' + (activeFilter === "Absent" ? "background:#dc2626;color:#ffffff;border:1px solid #dc2626;" : "background:#ffffff;color:#b91c1c;border:1px solid #fecaca;") + '">Absent (' + counts.absent + ')</button>' : '',
			'  </div>',

			activeTab === "attendance" ? [
				'  <div style="display:flex;align-items:center;justify-content:space-between;padding:2px 2px 0 2px;">',
				'    <span id="my-team-section-count" style="font-size:11px;font-weight:700;letter-spacing:0.04em;color:#64748b;">' + (activeFilter === "ALL" ? "TEAM" : activeFilter.toUpperCase()) + ' (' + filteredCount + ')</span>',
				(activeFilter !== "ALL" || activeScope !== "all" || searchQuery) ? '<button id="team-att-reset-filter" style="font-size:12px;font-weight:600;color:#2563eb;border:none;background:transparent;cursor:pointer;">Show All</button>' : '',
				'  </div>',
			].join("\n") : '',

			'  <div id="my-team-list-region">' + listHtml + '</div>',
			'</div>',
		].join("\n"));

		page.innerHTML = html.join("\n");
	}

	function getOrCreateMemberDialog() {
		var dlg = document.getElementById("my-team-member-dialog");
		if (!dlg) {
			dlg = document.createElement("dialog");
			dlg.id = "my-team-member-dialog";
			dlg.setAttribute("closedby", "any");
			dlg.className = "aion-dialog";
			dlg.style.cssText = "padding:0;border:none;border-radius:18px 18px 0 0;max-width:440px;width:100%;margin:auto auto 0 auto;background:#ffffff;box-shadow:0 -10px 30px rgba(0,0,0,0.18);overscroll-behavior:contain;";
			document.body.appendChild(dlg);

			// Safari pointer-position light-dismiss fallback
			dlg.addEventListener("click", function (e) {
				if (e.target === dlg) {
					var rect = dlg.getBoundingClientRect();
					if (e.clientY < rect.top || e.clientX < rect.left || e.clientX > rect.right) {
						dlg.close();
					}
					return;
				}
				if (e.target.closest && e.target.closest("#my-team-dlg-close")) {
					dlg.close();
				}
			});
		}
		return dlg;
	}

	function openMemberDetailDialog(employee, dateStr) {
		var dlg = getOrCreateMemberDialog();
		dlg.innerHTML = [
			'<div style="padding:16px 16px 24px 16px;font-family:inherit;">',
			'  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;">',
			'    <div style="font-size:15px;font-weight:700;color:#0f172a;">Loading member details...</div>',
			'    <button id="my-team-dlg-close" style="width:28px;height:28px;border-radius:9999px;border:none;background:#f1f5f9;color:#475569;font-size:14px;cursor:pointer;">✕</button>',
			'  </div>',
			'  <div class="aion-skeleton" style="height:68px;border-radius:12px;margin-bottom:10px;"></div>',
			'  <div class="aion-skeleton" style="height:40px;border-radius:12px;"></div>',
			'</div>',
		].join("\n");
		try {
			if (!dlg.open) dlg.showModal();
		} catch (e) {
			dlg.setAttribute("open", "true");
		}

		fetch("/api/method/hrms_custom.api.team_attendance.get_team_member_checkin_day", {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-Frappe-CSRF-Token": getCsrf(),
			},
			body: JSON.stringify({ employee: employee, date: dateStr }),
		})
			.then(function (r) { return r.json(); })
			.then(function (res) {
				var d = res && res.message;
				if (!d) throw new Error("Unable to load details.");

				var logs = d.logs || [];
				var logsHtml = logs.length
					? logs.map(function (l) {
						var badgeBg = l.log_type === "IN" ? "background:#ecfdf5;color:#047857;" : "background:#eff6ff;color:#1d4ed8;";
						var loc = l.location || l.device_id || "—";
						return [
							'<div style="padding:8px 12px;display:grid;grid-template-columns:68px 48px 1fr;align-items:center;gap:8px;font-size:12px;border-bottom:1px solid #f1f5f9;">',
							'  <span style="font-family:monospace;font-weight:600;color:#0f172a;">' + escapeHtml(l.time_str || l.time || "") + '</span>',
							'  <span style="padding:2px 6px;border-radius:6px;font-size:10px;font-weight:700;text-align:center;' + badgeBg + '">' + escapeHtml(l.log_type || "LOG") + (l.auto_closed ? "*" : "") + '</span>',
							'  <span style="color:#64748b;text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + escapeHtml(loc) + '</span>',
							'</div>',
						].join("\n");
					}).join("\n")
					: '<div style="padding:12px;text-align:center;font-size:12px;color:#64748b;">No check-in/out logs for this date.</div>';

				var bals = d.leave_balances || [];
				var balsHtml = bals.length
					? bals.map(function (b) {
						return '<span style="padding:4px 9px;border-radius:9999px;background:#f8fafc;border:1px solid #e2e8f0;font-size:11px;font-weight:600;color:#334155;">' + escapeHtml(b.leave_type) + ': ' + b.remaining_leaves + 'd</span>';
					}).join("")
					: '<span style="font-size:12px;color:#64748b;">No leave allocations active</span>';

				var impact = d.payroll_impact || {};
				var cardEmp = null;
				if (attendanceData && attendanceData.employees) {
					for (var ei = 0; ei < attendanceData.employees.length; ei++) {
						if (attendanceData.employees[ei].employee === employee) {
							cardEmp = attendanceData.employees[ei];
							break;
						}
					}
				}
				var statusText = d.attendance_status || "No Attendance";
				var impactLabel = impact.label || "";
				if (cardEmp && statusText === "No Attendance record" && (cardEmp.category === "Absent" || cardEmp.category === "Not Yet In")) {
					statusText = cardEmp.status_badge || cardEmp.category;
					if (impactLabel === "Unmarked / Holiday") impactLabel = "Unmarked";
				}
				dlg.innerHTML = [
					'<div style="padding:16px 16px 24px 16px;font-family:inherit;">',
					'  <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:10px;margin-bottom:10px;">',
					'    <div>',
					'      <div style="font-size:15px;font-weight:700;color:#0f172a;">' + escapeHtml(d.employee_name || employee) + '</div>',
					'      <div style="font-size:12px;color:#64748b;margin-top:2px;">' + escapeHtml(employee) + (d.designation ? " · " + escapeHtml(d.designation) : "") + ' · ' + escapeHtml(formatDisplayDate(dateStr)) + '</div>',
					'    </div>',
					'    <button id="my-team-dlg-close" style="width:28px;height:28px;border-radius:9999px;border:none;background:#f1f5f9;color:#475569;font-size:14px;cursor:pointer;flex-shrink:0;">✕</button>',
					'  </div>',
					'  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;font-size:12px;">',
					'    <span style="padding:3px 9px;border-radius:9999px;font-weight:600;white-space:nowrap;background:#f1f5f9;color:#0f172a;">' + escapeHtml(statusText) + (impactLabel ? " · " + escapeHtml(impactLabel) : "") + '</span>',
					'    <span style="color:#475569;white-space:nowrap;">Total: <b>' + escapeHtml(d.effective_duration || d.total_duration || "—") + '</b></span>',
					'  </div>',
					d.explanation_summary ? '<div style="padding:9px 11px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;font-size:12px;color:#334155;margin-bottom:10px;">' + escapeHtml(d.explanation_summary) + '</div>' : '',
					'  <div style="border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;margin-bottom:12px;">' + logsHtml + '</div>',
					'  <div>',
					'    <div style="font-size:10px;font-weight:700;letter-spacing:0.05em;color:#64748b;text-transform:uppercase;margin-bottom:6px;">Leave Balances</div>',
					'    <div style="display:flex;flex-wrap:wrap;gap:6px;">' + balsHtml + '</div>',
					'  </div>',
					'</div>',
				].join("\n");
			})
			.catch(function (err) {
				dlg.innerHTML = '<div style="padding:18px;font-size:13px;color:#dc2626;display:flex;justify-content:space-between;align-items:center;"><span>' + escapeHtml((err && err.message) || "Failed to load member details.") + '</span><button id="my-team-dlg-close" style="padding:4px 10px;border-radius:8px;border:none;background:#f1f5f9;color:#0f172a;cursor:pointer;">Close</button></div>';
			});
	}

	// Calendar Modal with fixed 36x36 circular selected-day badge
	var calViewYear = new Date().getFullYear();
	var calViewMonth = new Date().getMonth();
	var calSelectedDate = activeDate;

	function getOrCreateCalendarModal() {
		var modal = document.getElementById("team-att-calendar-modal");
		if (!modal) {
			modal = document.createElement("div");
			modal.id = "team-att-calendar-modal";
			modal.style.cssText = "position:fixed;inset:0;z-index:100000;background:rgba(15,23,42,0.45);display:none;align-items:center;justify-content:center;padding:16px;pointer-events:auto;";
			document.body.appendChild(modal);

			modal.addEventListener("click", function (e) {
				if (e.target === modal) { closeCalendarModal(); return; }
				if (e.target.closest("#cal-prev-month")) {
					e.preventDefault(); e.stopPropagation();
					calViewMonth--; if (calViewMonth < 0) { calViewMonth = 11; calViewYear--; }
					renderCalendarModalContent(); return;
				}
				if (e.target.closest("#cal-next-month")) {
					e.preventDefault(); e.stopPropagation();
					calViewMonth++; if (calViewMonth > 11) { calViewMonth = 0; calViewYear++; }
					renderCalendarModalContent(); return;
				}
				var dayCell = e.target.closest(".cal-day-cell");
				if (dayCell) {
					e.preventDefault(); e.stopPropagation();
					calSelectedDate = dayCell.getAttribute("data-date");
					renderCalendarModalContent(); return;
				}
				if (e.target.closest("#cal-cancel-btn")) {
					e.preventDefault(); e.stopPropagation();
					closeCalendarModal(); return;
				}
				if (e.target.closest("#cal-apply-btn")) {
					e.preventDefault(); e.stopPropagation();
					activeDate = calSelectedDate;
					closeCalendarModal();
					fetchAttendanceData(activeDate);
					if (activeTab === "tree") fetchTreeData(activeDate);
					return;
				}
			});
		}
		return modal;
	}

	function openCalendarModal() {
		var parts = activeDate.split("-");
		calViewYear = parseInt(parts[0], 10);
		calViewMonth = parseInt(parts[1], 10) - 1;
		calSelectedDate = activeDate;
		var modal = getOrCreateCalendarModal();
		modal.style.display = "flex";
		renderCalendarModalContent();
	}

	function closeCalendarModal() {
		var modal = document.getElementById("team-att-calendar-modal");
		if (modal) modal.style.display = "none";
	}

	function renderCalendarModalContent() {
		var modal = document.getElementById("team-att-calendar-modal");
		if (!modal || modal.style.display === "none") return;

		var months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
		var monthName = months[calViewMonth] + " " + calViewYear;
		var firstDayOfWeek = new Date(calViewYear, calViewMonth, 1).getDay();
		var daysInMonth = new Date(calViewYear, calViewMonth + 1, 0).getDate();

		var html = [
			'<div style="background:#ffffff;border-radius:16px;width:100%;max-width:340px;padding:18px;box-shadow:0 20px 40px rgba(0,0,0,0.2);box-sizing:border-box;">',
			'  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;">',
			'    <button id="cal-prev-month" style="width:32px;height:32px;border-radius:9999px;border:none;background:#f8fafc;color:#475569;cursor:pointer;font-size:16px;">‹</button>',
			'    <span style="font-size:15px;font-weight:700;color:#0f172a;">' + monthName + '</span>',
			'    <button id="cal-next-month" style="width:32px;height:32px;border-radius:9999px;border:none;background:#f8fafc;color:#475569;cursor:pointer;font-size:16px;">›</button>',
			'  </div>',
			'  <div style="display:grid;grid-template-columns:repeat(7,1fr);gap:4px;text-align:center;margin-bottom:6px;font-size:11px;font-weight:700;color:#94a3b8;">',
			'    <span>Su</span><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span>',
			'  </div>',
			'  <div style="display:grid;grid-template-columns:repeat(7,1fr);gap:4px;text-align:center;margin-bottom:16px;">',
		];

		for (var b = 0; b < firstDayOfWeek; b++) {
			html.push('<div style="height:36px;"></div>');
		}
		for (var day = 1; day <= daysInMonth; day++) {
			var mStr = ("0" + (calViewMonth + 1)).slice(-2);
			var dStr = ("0" + day).slice(-2);
			var cellDate = calViewYear + "-" + mStr + "-" + dStr;
			var isSelected = (cellDate === calSelectedDate);
			var selStyle = isSelected
				? "background:#111827;color:#ffffff;font-weight:700;"
				: "background:transparent;color:#334155;font-weight:500;";
			html.push('<button class="cal-day-cell" data-date="' + cellDate + '" style="width:36px;height:36px;margin:0 auto;border-radius:9999px;border:none;display:flex;align-items:center;justify-content:center;font-size:13px;cursor:pointer;' + selStyle + '">' + day + '</button>');
		}
		html.push(
			'  </div>',
			'  <div style="display:flex;align-items:center;justify-content:flex-end;gap:10px;padding-top:12px;border-top:1px solid #f1f5f9;">',
			'    <button id="cal-cancel-btn" style="padding:8px 14px;border-radius:8px;border:none;background:transparent;color:#475569;font-size:13px;font-weight:600;cursor:pointer;">Cancel</button>',
			'    <button id="cal-apply-btn" style="padding:8px 16px;border-radius:8px;border:none;background:#111827;color:#ffffff;font-size:13px;font-weight:600;cursor:pointer;">Apply</button>',
			'  </div>',
			'</div>'
		);
		modal.innerHTML = html.join("\n");
	}

	window.addEventListener("hashchange", function () {
		if (window.location.hash === "#team-attendance") {
			openTeamAttendancePage();
		} else {
			var dlg = document.getElementById("my-team-member-dialog");
			if (dlg && dlg.open) dlg.close();
			var page = document.getElementById("team-attendance-page-container");
			if (page && page.style.display !== "none") {
				page.style.display = "none";
				document.body.style.overflow = "";
			}
		}
	});

	window.addEventListener("popstate", function () {
		var dlg = document.getElementById("my-team-member-dialog");
		if (dlg && dlg.open) {
			dlg.close();
			return;
		}
		if (window.location.hash !== "#team-attendance") {
			var page = document.getElementById("team-attendance-page-container");
			if (page && page.style.display !== "none") {
				page.style.display = "none";
				document.body.style.overflow = "";
			}
		}
	});

	window.addEventListener("hrms:refresh-data", function () {
		attendanceData = null;
		treeData = null;
		var page = document.getElementById("team-attendance-page-container");
		if (page && page.style.display !== "none") {
			fetchAttendanceData(activeDate);
			if (activeTab === "tree") fetchTreeData(activeDate);
		}
	});

	function scan() {
		if (isGuestOrLogin()) {
			isManager = null;
			window.aionionIsTeamManager = false;
			attendanceData = null;
			treeData = null;
			return;
		}
		checkManagerStatus(function (isMgr) {
			if (isMgr) {
				ensureQuickLink();
				if (window.location.hash === "#team-attendance") {
					var page = document.getElementById("team-attendance-page-container");
					if (!page || page.style.display === "none") {
						openTeamAttendancePage();
					}
				}
			}
		});
	}

	var scanPending = null;
	function scheduleScan() {
		if (scanPending) return;
		scanPending = requestAnimationFrame(function () {
			scanPending = null;
			scan();
		});
	}

	var observer = new MutationObserver(function (mutations) {
		for (var i = 0; i < mutations.length; i++) {
			var target = mutations[i].target;
			if (target && target.closest && (
				target.closest("#team-attendance-page-container") ||
				target.closest("#team-att-calendar-modal") ||
				target.closest("#my-team-member-dialog")
			)) {
				continue;
			}
			scheduleScan();
			break;
		}
	});
	observer.observe(document.body, { subtree: true, childList: true });

	scheduleScan();
	setInterval(scheduleScan, 1500);
})();
