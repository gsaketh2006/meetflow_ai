document.addEventListener("DOMContentLoaded", () => {
    const fileInput = document.getElementById("file-input");
    const dropZone = document.getElementById("drop-zone");
    const processBtn = document.getElementById("process-btn");
    const saveBtn = document.getElementById("save-btn");
    const statusContainer = document.getElementById("status-container");
    const statusText = document.getElementById("status-text");
    const progressBar = document.getElementById("progress-bar");
    const aiStats = document.getElementById("ai-stats");
    const taskFeed = document.getElementById("task-feed");
    const placeholder = document.getElementById("placeholder-view");
    const confidenceFilter = document.getElementById("confidence-filter");
    const sortBtn = document.getElementById("sort-confidence");
    const notifyAllToggle = document.getElementById("notify-all-24h");

    let currentTasks = [];
    let selectedFile = null;
    let currentFilter = "all";
    let sortMode = "none"; // "none" | "desc" | "asc"

    function escapeHtml(str) {
        const div = document.createElement("div");
        div.textContent = str == null ? "" : String(str);
        return div.innerHTML;
    }

    // Drag and Drop Handling
    dropZone.addEventListener("click", () => fileInput.click());

    dropZone.addEventListener("dragover", (e) => {
        e.preventDefault();
        dropZone.classList.add("active");
    });

    ["dragleave", "dragend"].forEach(type => {
        dropZone.addEventListener(type, () => dropZone.classList.remove("active"));
    });

    dropZone.addEventListener("drop", (e) => {
        e.preventDefault();
        dropZone.classList.remove("active");
        if (e.dataTransfer.files.length) {
            handleFileSelection(e.dataTransfer.files[0]);
        }
    });

    fileInput.addEventListener("change", () => {
        if (fileInput.files.length) {
            handleFileSelection(fileInput.files[0]);
        }
    });

    function handleFileSelection(file) {
        if (!file.name.toLowerCase().endsWith(".txt")) {
            alert("Invalid file type. Please select a .txt file.");
            fileInput.value = "";
            selectedFile = null;
            return;
        }
        selectedFile = file;
        dropZone.innerHTML = `
            <i class="fas fa-file-alt fa-3x mb-3 text-success"></i>
            <h6 class="mb-1">${escapeHtml(file.name)}</h6>
            <p class="small text-secondary">${(file.size / 1024).toFixed(2)} KB</p>
        `;
        processBtn.classList.remove("disabled");
        processBtn.disabled = false;
    }

    // Main AI Orchestration
    processBtn.addEventListener("click", async () => {
        if (!selectedFile || processBtn.classList.contains("disabled")) return;

        // Reset state
        processBtn.classList.add("disabled");
        processBtn.disabled = true;
        statusContainer.classList.remove("d-none");
        aiStats.classList.add("d-none");
        taskFeed.classList.add("d-none");
        placeholder.classList.remove("d-none");

        // AI "Thinking" stages
        const stages = [
            { text: "Scanning transcript...", p: 25 },
            { text: "Extracting entities...", p: 50 },
            { text: "Calibrating priorities...", p: 75 },
            { text: "Finalizing plan...", p: 90 }
        ];

        let idx = 0;
        const stageInterval = setInterval(() => {
            if (idx < stages.length) {
                statusText.innerText = stages[idx].text;
                progressBar.style.width = `${stages[idx].p}%`;
                idx++;
            }
        }, 1000);

        const formData = new FormData();
        formData.append("file", selectedFile);

        try {
            const res = await fetch("/upload_notes", {
                method: "POST",
                body: formData
            });

            clearInterval(stageInterval);

            if (res.status === 401) {
                const authData = await res.json().catch(() => ({}));
                alert(authData.error || "Session expired. Please sign in again.");
                window.location.href = authData.redirect || "/";
                return;
            }

            const data = await res.json();

            if (res.ok) {
                progressBar.style.width = "100%";
                statusText.innerText = "Orchestration Complete!";
                setTimeout(() => {
                    currentTasks = data.tasks || [];
                    currentFilter = "all";
                    sortMode = "none";
                    if (confidenceFilter) confidenceFilter.value = "all";
                    if (notifyAllToggle) notifyAllToggle.checked = false;
                    renderDashboard(data);
                }, 500);
            } else {
                alert(data.error || "Processing failed");
                resetUI();
            }
        } catch (err) {
            clearInterval(stageInterval);
            alert("Network error. Please check your connection.");
            resetUI();
        }
    });

    function renderDashboard(data) {
        statusContainer.classList.add("d-none");
        placeholder.classList.add("d-none");
        taskFeed.classList.remove("d-none");
        aiStats.classList.remove("d-none");
        document.getElementById("stats-overview").classList.remove("d-none");

        document.getElementById("meta-confidence").innerText = `${data.confidence_score}%`;
        document.getElementById("meta-time").innerText = `${data.processing_time}s`;

        const tasks = data.tasks || [];
        currentTasks = tasks;

        // Update Stats
        const highCount = tasks.filter(t => (t.priority || "").toLowerCase() === "high").length;
        const deadlineCount = tasks.filter(t => t.deadline && !t.deadline.toLowerCase().includes("no deadline")).length;

        document.getElementById("stat-total").innerText = tasks.length;
        document.getElementById("stat-high").innerText = highCount;
        document.getElementById("stat-deadlines").innerText = deadlineCount;

        applyFilterAndSort();
        window.MeetFlowNotifications?.setDraftTasks(currentTasks);

        // Initialize Tooltips safely
        const tooltipTriggerList = [].slice.call(document.querySelectorAll('[data-bs-toggle="tooltip"]'));
        tooltipTriggerList.forEach(el => bootstrap.Tooltip.getOrCreateInstance(el));
    }

    function getReminderStatusText(task) {
        if (!task.deadline_at) {
            return "Set date & time to enable 24h alert";
        }
        const deadlineMs = new Date(task.deadline_at).getTime();
        if (Number.isNaN(deadlineMs)) {
            return "Invalid date/time";
        }
        const notifyMs = deadlineMs - 24 * 60 * 60 * 1000;
        const now = Date.now();
        if (!task.notify_24h) {
            const alertStr = new Date(notifyMs).toLocaleString([], {
                month: "short",
                day: "numeric",
                hour: "2-digit",
                minute: "2-digit",
            });
            return `24h alert would trigger ${alertStr}`;
        }
        if (now >= deadlineMs) {
            return "Deadline passed — email & alert active (save to persist)";
        }
        if (now >= notifyMs) {
            return "Within 24h — email & alert active (save to persist)";
        }
        const alertStr = new Date(notifyMs).toLocaleString([], {
            month: "short",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
        });
        return `Email & alert scheduled for ${alertStr} (save to persist)`;
    }

    function applyFilterAndSort() {
        let result = [...currentTasks];

        if (currentFilter === "high") {
            result = result.filter(t => (t.confidence || 0) >= 0.8);
        } else if (currentFilter === "medium") {
            result = result.filter(t => (t.confidence || 0) >= 0.6 && (t.confidence || 0) < 0.8);
        }

        if (sortMode === "asc") {
            result.sort((a, b) => (a.confidence || 0) - (b.confidence || 0));
        } else if (sortMode === "desc") {
            result.sort((a, b) => (b.confidence || 0) - (a.confidence || 0));
        }

        displayTasks(result);
    }

    function displayTasks(tasks) {
        const sections = {
            high: document.querySelector("#section-high .task-container"),
            medium: document.querySelector("#section-medium .task-container"),
            low: document.querySelector("#section-low .task-container")
        };

        Object.values(sections).forEach(s => s.innerHTML = "");

        tasks.forEach((t, i) => {
            const rawPriority = (t.priority || "Low").toLowerCase();
            const p = sections[rawPriority] ? rawPriority : "low";
            const container = sections[p];

            const confPercent = Math.round((t.confidence || 0) * 100);
            let confClass = "conf-low";
            if (confPercent >= 80) confClass = "conf-high";
            else if (confPercent >= 60) confClass = "conf-medium";

            const card = document.createElement("div");
            card.className = `glass task-card priority-${p}`;
            card.style.animation = `slideIn 0.5s ease-out ${i * 0.1}s backwards`;

            card.innerHTML = `
                <div class="d-flex justify-content-between align-items-start">
                    <h6 class="fw-bold mb-2">● ${escapeHtml(t.task)}</h6>
                    <span class="badge badge-${p}">${escapeHtml(t.priority || "Low")}</span>
                </div>
                <div class="row g-2 text-secondary small pt-2">
                    <div class="col-6"><i class="fas fa-user-circle me-1"></i> ${escapeHtml(t.assignee || "Team")}</div>
                    <div class="col-6 text-end"><i class="fas fa-calendar-alt me-1"></i> ${escapeHtml(t.deadline || "No deadline")}</div>
                </div>
                <!-- 24h Deadline Notification Option -->
                <div class="task-reminder-row mt-3 pt-2">
                    <div class="d-flex flex-wrap justify-content-between align-items-center gap-2">
                        <div class="form-check form-switch mb-0">
                            <input class="form-check-input task-notify-toggle" type="checkbox" role="switch" id="notify-task-${i}" ${t.notify_24h ? "checked" : ""}>
                            <label class="form-check-label small text-white" for="notify-task-${i}">
                                <i class="fas fa-bell me-1 text-warning"></i> Notify 24h before deadline
                            </label>
                        </div>
                        <input type="datetime-local" class="form-control form-control-sm glass reminder-datetime-input" value="${escapeHtml(t.deadline_at || "")}" title="Deadline completion date and time">
                    </div>
                    <div class="reminder-status-hint small text-secondary mt-1">${escapeHtml(getReminderStatusText(t))}</div>
                </div>
                <!-- Confidence Indicator -->
                <div class="confidence-container" data-bs-toggle="tooltip" title="This score represents how certain the AI is about this extracted task.">
                    <div class="confidence-label">
                        <span>Confidence</span>
                        <span>${confPercent}%</span>
                    </div>
                    <div class="confidence-bar-bg">
                        <div class="confidence-bar-fill ${confClass}" style="width: ${confPercent}%"></div>
                    </div>
                </div>
            `;

            const notifyToggle = card.querySelector(".task-notify-toggle");
            const dtInput = card.querySelector(".reminder-datetime-input");
            const hintEl = card.querySelector(".reminder-status-hint");

            notifyToggle.addEventListener("change", async () => {
                if (notifyToggle.checked && !dtInput.value) {
                    notifyToggle.checked = false;
                    t.notify_24h = false;
                    hintEl.textContent = "Please choose a completion date & time first.";
                    hintEl.classList.add("text-warning");
                    dtInput.focus();
                    return;
                }
                hintEl.classList.remove("text-warning");
                t.notify_24h = notifyToggle.checked;
                hintEl.textContent = getReminderStatusText(t);
                if (t.notify_24h && "Notification" in window && Notification.permission === "default") {
                    await window.MeetFlowNotifications?.requestPermission();
                }
                window.MeetFlowNotifications?.setDraftTasks(currentTasks);
            });

            dtInput.addEventListener("change", () => {
                t.deadline_at = dtInput.value;
                if (!dtInput.value && t.notify_24h) {
                    t.notify_24h = false;
                    notifyToggle.checked = false;
                }
                hintEl.classList.remove("text-warning");
                hintEl.textContent = getReminderStatusText(t);
                window.MeetFlowNotifications?.setDraftTasks(currentTasks);
            });

            container.appendChild(card);
        });

        // Hide empty sections
        Object.keys(sections).forEach(k => {
            const sec = document.getElementById(`section-${k}`);
            sections[k].children.length === 0 ? sec.classList.add("d-none") : sec.classList.remove("d-none");
        });
    }

    // Filtering logic
    confidenceFilter.addEventListener("change", (e) => {
        currentFilter = e.target.value;
        applyFilterAndSort();
    });

    // Sorting logic
    sortBtn.addEventListener("click", () => {
        sortMode = sortMode === "desc" ? "asc" : "desc";
        applyFilterAndSort();
    });

    // Global 24h alerts toggle
    if (notifyAllToggle) {
        notifyAllToggle.addEventListener("change", async () => {
            const enable = notifyAllToggle.checked;
            let enabledCount = 0;
            currentTasks.forEach(t => {
                if (enable) {
                    if (t.deadline_at) {
                        t.notify_24h = true;
                        enabledCount++;
                    }
                } else {
                    t.notify_24h = false;
                }
            });
            if (enable && enabledCount === 0 && currentTasks.length > 0) {
                alert("No tasks have an auto-detected date/time yet. Set a completion date & time on any task card to enable its 24h alert.");
                notifyAllToggle.checked = false;
                return;
            }
            if (enable && "Notification" in window && Notification.permission === "default") {
                await window.MeetFlowNotifications?.requestPermission();
            }
            applyFilterAndSort();
            window.MeetFlowNotifications?.setDraftTasks(currentTasks);
        });
    }

    // Database Persistence
    saveBtn.addEventListener("click", async () => {
        if (!currentTasks.length) return;

        saveBtn.disabled = true;
        saveBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Saving...';

        try {
            const res = await fetch("/save_tasks", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ tasks: currentTasks })
            });

            if (res.status === 401) {
                const authData = await res.json().catch(() => ({}));
                alert(authData.error || "Session expired. Please sign in again.");
                window.location.href = authData.redirect || "/";
                return;
            }

            if (res.ok) {
                saveBtn.innerHTML = '<i class="fas fa-check me-2"></i> Saved to History';
                saveBtn.classList.remove("btn-success");
                saveBtn.classList.add("btn-outline-success");
                setTimeout(() => {
                    window.location.href = "/history";
                }, 1000);
            } else {
                const data = await res.json().catch(() => ({}));
                alert(data.error || "Save failed");
                saveBtn.disabled = false;
                saveBtn.innerHTML = '<i class="fas fa-save me-2"></i> Save to Database';
            }
        } catch (err) {
            alert("Database connection error");
            saveBtn.disabled = false;
            saveBtn.innerHTML = '<i class="fas fa-save me-2"></i> Save to Database';
        }
    });

    function resetUI() {
        statusContainer.classList.add("d-none");
        if (selectedFile) {
            processBtn.classList.remove("disabled");
            processBtn.disabled = false;
        }
        progressBar.style.width = "0%";
    }

    const fullReset = () => {
        // Clear state
        currentTasks = [];
        selectedFile = null;
        currentFilter = "all";
        sortMode = "none";
        fileInput.value = "";
        if (confidenceFilter) confidenceFilter.value = "all";
        if (notifyAllToggle) notifyAllToggle.checked = false;
        window.MeetFlowNotifications?.setDraftTasks([]);

        // Reset Drop Zone
        dropZone.innerHTML = `
            <i class="fas fa-cloud-upload-alt fa-3x mb-3 text-primary"></i>
            <h6 class="mb-1">Drop file here</h6>
            <p class="small text-secondary">or click to browse</p>
        `;

        // Hide/Show areas
        taskFeed.classList.add("d-none");
        aiStats.classList.add("d-none");
        document.getElementById("stats-overview").classList.add("d-none");
        placeholder.classList.remove("d-none");
        statusContainer.classList.add("d-none");

        // Reset buttons
        processBtn.classList.add("disabled");
        processBtn.disabled = true;
        saveBtn.disabled = false;
        saveBtn.innerHTML = '<i class="fas fa-save me-2"></i> Save to Database';
        saveBtn.className = "btn btn-success flex-grow-1 py-3 rounded-pill fw-bold shadow-lg";

        // Reset stats
        document.getElementById("stat-total").innerText = "0";
        document.getElementById("stat-high").innerText = "0";
        document.getElementById("stat-deadlines").innerText = "0";

        // Reset progress bar
        progressBar.style.width = "0%";

        // Scroll to top smoothly
        window.scrollTo({ top: 0, behavior: 'smooth' });
    };

    // Attach Refresh Listeners
    document.getElementById("refresh-btn")?.addEventListener("click", fullReset);
    document.getElementById("reset-dashboard-sidebar")?.addEventListener("click", fullReset);

    // Export functionality
    document.getElementById("export-btn")?.addEventListener("click", () => {
        window.print();
    });
});
