(() => {
    const SHOWN_KEY = "meetflow_shown_notifs_v1";
    let draftTasks = [];
    let dismissedDraftKeys = new Set();
    let serverNotifications = [];
    let activeCount = 0;
    let emailConfigured = false;
    let currentUserEmail = "";

    function escapeHtml(str) {
        const div = document.createElement("div");
        div.textContent = str == null ? "" : String(str);
        return div.innerHTML;
    }

    function getShownSet() {
        try {
            const raw = sessionStorage.getItem(SHOWN_KEY);
            return new Set(raw ? JSON.parse(raw) : []);
        } catch {
            return new Set();
        }
    }

    function markShown(key) {
        try {
            const set = getShownSet();
            set.add(key);
            sessionStorage.setItem(SHOWN_KEY, JSON.stringify([...set]));
        } catch {
            // ignore storage errors
        }
    }

    function formatRemaining(seconds) {
        if (seconds < 0) {
            const hrs = Math.floor(Math.abs(seconds) / 3600);
            const mins = Math.floor((Math.abs(seconds) % 3600) / 60);
            return hrs > 0 ? `Overdue by ${hrs}h ${mins}m` : `Overdue by ${mins}m`;
        }
        const hrs = Math.floor(seconds / 3600);
        const mins = Math.floor((seconds % 3600) / 60);
        if (hrs > 0) return `Due in ${hrs}h ${mins}m`;
        return `Due in ${Math.max(1, mins)}m`;
    }

    function formatLocalDateTime(isoStr) {
        if (!isoStr) return "";
        const d = new Date(isoStr);
        if (Number.isNaN(d.getTime())) return isoStr;
        return d.toLocaleString([], {
            month: "short",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
        });
    }

    function getDueDraftNotifications() {
        const now = Date.now();
        const due = [];
        draftTasks.forEach((t, idx) => {
            if (!t.notify_24h || !t.deadline_at) return;
            const draftKey = `draft:${idx}:${t.task}:${t.deadline_at}`;
            if (dismissedDraftKeys.has(draftKey)) return;
            const deadlineMs = new Date(t.deadline_at).getTime();
            if (Number.isNaN(deadlineMs)) return;
            const notifyMs = deadlineMs - 24 * 60 * 60 * 1000;
            if (now >= notifyMs) {
                const remainingSeconds = Math.floor((deadlineMs - now) / 1000);
                due.push({
                    id: draftKey,
                    isDraft: true,
                    task: t.task,
                    assignee: t.assignee || "Team",
                    deadline_at: t.deadline_at,
                    priority: t.priority || "Low",
                    remaining_seconds: remainingSeconds,
                    status: remainingSeconds < 0 ? "overdue" : "due_soon",
                });
            }
        });
        return due;
    }

    function ensureToastContainer() {
        let container = document.getElementById("notif-toast-container");
        if (!container) {
            container = document.createElement("div");
            container.id = "notif-toast-container";
            container.className = "notif-toast-container";
            document.body.appendChild(container);
        }
        return container;
    }

    function showInAppToast(item) {
        const container = ensureToastContainer();
        const toast = document.createElement("div");
        toast.className = "glass notif-toast animate-slide-up";
        const statusText = formatRemaining(item.remaining_seconds);
        const isOverdue = item.status === "overdue";

        toast.innerHTML = `
            <div class="d-flex align-items-start gap-3">
                <div class="notif-toast-icon ${isOverdue ? "text-danger" : "text-warning"}">
                    <i class="fas fa-bell"></i>
                </div>
                <div class="flex-grow-1 min-w-0">
                    <div class="d-flex justify-content-between align-items-center mb-1">
                        <span class="small fw-bold ${isOverdue ? "text-danger" : "text-warning"}">
                            24h Deadline Alert · ${escapeHtml(statusText)}
                        </span>
                        <button type="button" class="btn-close btn-close-white btn-sm ms-2" aria-label="Close"></button>
                    </div>
                    <div class="fw-semibold text-white small text-truncate">${escapeHtml(item.task)}</div>
                    <div class="small text-secondary mt-1">
                        <i class="fas fa-user me-1"></i>${escapeHtml(item.assignee || "Team")}
                        · <i class="fas fa-clock ms-1 me-1"></i>${escapeHtml(formatLocalDateTime(item.deadline_at))}
                    </div>
                </div>
            </div>
        `;

        toast.querySelector(".btn-close").addEventListener("click", () => toast.remove());
        container.appendChild(toast);

        setTimeout(() => {
            if (toast.parentNode) toast.remove();
        }, 9000);
    }

    function fireBrowserNotification(item) {
        if (!("Notification" in window) || Notification.permission !== "granted") return;
        try {
            const title = item.status === "overdue"
                ? `Deadline Overdue: ${item.task}`
                : `24h Deadline Reminder: ${item.task}`;
            const body = `${formatRemaining(item.remaining_seconds)} (${formatLocalDateTime(item.deadline_at)}) — Assignee: ${item.assignee || "Team"}`;
            new Notification(title, { body, tag: `meetflow-${item.id}` });
        } catch {
            // ignore environments where Notification constructor is restricted
        }
    }

    function updatePermissionUI() {
        const permBtn = document.getElementById("enable-browser-notif-btn");
        const permStatus = document.getElementById("browser-notif-status");
        if (!permBtn || !permStatus) return;

        if (!("Notification" in window)) {
            permStatus.textContent = "Unsupported";
            permBtn.classList.add("d-none");
            return;
        }

        const perm = Notification.permission;
        if (perm === "granted") {
            permStatus.textContent = "Browser Alerts On";
            permStatus.className = "badge bg-success bg-opacity-25 text-success";
            permBtn.classList.add("d-none");
        } else if (perm === "denied") {
            permStatus.textContent = "Blocked in Browser";
            permStatus.className = "badge bg-danger bg-opacity-25 text-danger";
            permBtn.classList.add("d-none");
        } else {
            permStatus.textContent = "Browser Alerts Off";
            permStatus.className = "badge bg-secondary bg-opacity-25 text-secondary";
            permBtn.classList.remove("d-none");
        }
    }

    function renderDropdown() {
        const badge = document.getElementById("notif-badge");
        const list = document.getElementById("notif-list");
        const meta = document.getElementById("notif-scheduled-meta");
        const emailStatusEl = document.getElementById("email-notif-status");
        if (!badge || !list) return;

        if (emailStatusEl) {
            if (emailConfigured) {
                emailStatusEl.innerHTML = `<i class="fas fa-envelope text-success me-1"></i> Email alerts active for <strong class="text-white">${escapeHtml(currentUserEmail)}</strong>`;
            } else {
                emailStatusEl.innerHTML = `<i class="fas fa-exclamation-circle text-warning me-1"></i> Email target: <strong class="text-white">${escapeHtml(currentUserEmail || "your email")}</strong> · Add <code>SMTP_HOST</code>, <code>SMTP_USER</code>, <code>SMTP_PASSWORD</code> in <code>.env</code> to send emails.`;
            }
        }

        const draftDue = getDueDraftNotifications();
        const combined = [...serverNotifications, ...draftDue];

        if (combined.length > 0) {
            badge.textContent = String(combined.length);
            badge.classList.remove("d-none");
        } else {
            badge.classList.add("d-none");
        }

        const draftScheduledCount = draftTasks.filter(t => t.notify_24h && t.deadline_at).length;
        const totalScheduled = activeCount + draftScheduledCount;
        if (meta) {
            meta.textContent = `${totalScheduled} active 24h reminder${totalScheduled === 1 ? "" : "s"} scheduled`;
        }

        updatePermissionUI();

        if (combined.length === 0) {
            list.innerHTML = `
                <div class="text-center text-secondary py-3 small">
                    <i class="fas fa-check-circle text-success mb-2 d-block fa-lg"></i>
                    No deadlines within the next 24 hours.
                </div>
            `;
            return;
        }

        list.innerHTML = "";
        combined.forEach(item => {
            const row = document.createElement("div");
            row.className = "notif-item";
            const isOverdue = item.status === "overdue";
            let emailBadge = "";
            if (!item.isDraft) {
                if (item.email_sent) {
                    emailBadge = `<span class="badge bg-success bg-opacity-25 text-success ms-1" style="font-size:0.65rem;">Email Sent</span>`;
                } else if (item.email_error) {
                    emailBadge = `<span class="badge bg-danger bg-opacity-25 text-danger ms-1" style="font-size:0.65rem;" title="${escapeHtml(item.email_error)}">Email Failed</span>`;
                }
            }
            row.innerHTML = `
                <div class="d-flex justify-content-between align-items-start gap-2">
                    <div class="min-w-0">
                        <div class="small fw-bold ${isOverdue ? "text-danger" : "text-warning"}">
                            ${escapeHtml(formatRemaining(item.remaining_seconds))}${emailBadge}
                        </div>
                        <div class="small fw-semibold text-white text-truncate" title="${escapeHtml(item.task)}">
                            ${escapeHtml(item.task)}
                        </div>
                        <div class="text-secondary" style="font-size: 0.72rem;">
                            ${escapeHtml(item.assignee || "Team")} · Due ${escapeHtml(formatLocalDateTime(item.deadline_at))}
                        </div>
                    </div>
                    <button class="btn btn-sm btn-outline-secondary py-0 px-2 rounded-pill notif-dismiss-btn" title="Dismiss">
                        <i class="fas fa-times"></i>
                    </button>
                </div>
            `;
            row.querySelector(".notif-dismiss-btn").addEventListener("click", async (e) => {
                e.stopPropagation();
                if (item.isDraft) {
                    dismissedDraftKeys.add(item.id);
                    renderDropdown();
                    return;
                }
                try {
                    const res = await fetch(`/api/notifications/${encodeURIComponent(item.id)}/dismiss`, {
                        method: "POST",
                    });
                    if (res.ok) {
                        serverNotifications = serverNotifications.filter(n => n.id !== item.id);
                        activeCount = Math.max(0, activeCount - 1);
                        renderDropdown();
                    }
                } catch {
                    // ignore transient network errors
                }
            });
            list.appendChild(row);
        });

        // Fire popups/toasts once per session per triggered reminder
        const shown = getShownSet();
        combined.forEach(item => {
            const key = `${item.id}:${item.deadline_at}`;
            if (!shown.has(key)) {
                markShown(key);
                showInAppToast(item);
                fireBrowserNotification(item);
            }
        });
    }

    async function fetchServerNotifications() {
        try {
            const res = await fetch("/api/notifications", {
                headers: { Accept: "application/json" },
            });
            if (!res.ok) return;
            const data = await res.json();
            serverNotifications = data.notifications || [];
            activeCount = data.active_count || 0;
            emailConfigured = Boolean(data.email_configured);
            currentUserEmail = data.user_email || "";
            renderDropdown();
        } catch {
            // silent poll failure
        }
    }

    window.MeetFlowNotifications = {
        refresh: fetchServerNotifications,
        setDraftTasks(tasks) {
            draftTasks = Array.isArray(tasks) ? tasks : [];
            renderDropdown();
        },
        async requestPermission() {
            if (!("Notification" in window)) {
                alert("Desktop notifications are not supported in this browser.");
                return false;
            }
            const res = await Notification.requestPermission();
            updatePermissionUI();
            return res === "granted";
        },
        triggerTestAlert() {
            const demoItem = {
                id: `test-${Date.now()}`,
                task: "Sample 24h Deadline Reminder",
                assignee: "You",
                deadline_at: new Date(Date.now() + 23.5 * 3600 * 1000).toISOString().slice(0, 16),
                remaining_seconds: 23.5 * 3600,
                status: "due_soon",
            };
            showInAppToast(demoItem);
            fireBrowserNotification(demoItem);
        },
    };

    document.addEventListener("DOMContentLoaded", () => {
        const bellBtn = document.getElementById("notif-bell-btn");
        const dropdown = document.getElementById("notif-dropdown");
        const enableBtn = document.getElementById("enable-browser-notif-btn");
        const testBtn = document.getElementById("test-notif-btn");
        const testEmailBtn = document.getElementById("test-email-btn");

        if (bellBtn && dropdown) {
            bellBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                dropdown.classList.toggle("d-none");
            });

            document.addEventListener("click", (e) => {
                if (!dropdown.contains(e.target) && !bellBtn.contains(e.target)) {
                    dropdown.classList.add("d-none");
                }
            });
        }

        if (enableBtn) {
            enableBtn.addEventListener("click", async (e) => {
                e.stopPropagation();
                await window.MeetFlowNotifications.requestPermission();
            });
        }

        if (testBtn) {
            testBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                window.MeetFlowNotifications.triggerTestAlert();
            });
        }

        if (testEmailBtn) {
            testEmailBtn.addEventListener("click", async (e) => {
                e.stopPropagation();
                const origHtml = testEmailBtn.innerHTML;
                testEmailBtn.disabled = true;
                testEmailBtn.innerHTML = '<span class="spinner-border spinner-border-sm"></span>';
                try {
                    const res = await fetch("/api/notifications/test-email", { method: "POST" });
                    const data = await res.json().catch(() => ({}));
                    if (res.ok && data.success) {
                        alert(data.message || "Test email sent!");
                    } else {
                        alert(data.error || "Failed to send test email.");
                    }
                } catch {
                    alert("Network error while sending test email.");
                } finally {
                    testEmailBtn.disabled = false;
                    testEmailBtn.innerHTML = origHtml;
                }
            });
        }

        updatePermissionUI();
        fetchServerNotifications();
        setInterval(fetchServerNotifications, 30000);
    });
})();
