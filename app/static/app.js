const TOKEN_KEY = "matrix_jwt_token";
let currentUser = null;
let pollTimer = null;
let currentView = "client";
let cachedTasks = [];

const protoBadge = document.getElementById("proto-badge");
const instanceBadge = document.getElementById("instance-badge");
const pingLbBtn = document.getElementById("ping-lb-btn");
const userPanel = document.getElementById("user-panel");
const userDisplay = document.getElementById("user-display");
const adminBadge = document.getElementById("admin-badge");
const logoutBtn = document.getElementById("logout-btn");
const alertBox = document.getElementById("alert-box");

const authSection = document.getElementById("auth-section");
const dashboardSection = document.getElementById("dashboard-section");
const tabLogin = document.getElementById("tab-login");
const tabRegister = document.getElementById("tab-register");
const loginForm = document.getElementById("login-form");
const registerForm = document.getElementById("register-form");

const viewClientBtn = document.getElementById("view-client-btn");
const viewAdminBtn = document.getElementById("view-admin-btn");
const clientView = document.getElementById("client-view");
const adminView = document.getElementById("admin-view");

const taskForm = document.getElementById("task-form");
const rowsAInput = document.getElementById("rows-a");
const colsAInput = document.getElementById("cols-a");
const colsBInput = document.getElementById("cols-b");
const minValInput = document.getElementById("min-val");
const maxValInput = document.getElementById("max-val");
const seedInput = document.getElementById("random-seed");
const complexityPreview = document.getElementById("complexity-preview");

const activeTasksContainer = document.getElementById("active-tasks-container");
const historyTbody = document.getElementById("history-tbody");
const refreshHistoryBtn = document.getElementById("refresh-history-btn");

const admLoad = document.getElementById("adm-load");
const admWorkersCap = document.getElementById("adm-workers-cap");
const admCpu = document.getElementById("adm-cpu");
const admRam = document.getElementById("adm-ram");
const admAvgTime = document.getElementById("adm-avg-time");
const admActive = document.getElementById("adm-active");
const admQueued = document.getElementById("adm-queued");
const admCompleted = document.getElementById("adm-completed");
const admFailed = document.getElementById("adm-failed");
const admScaleEvent = document.getElementById("adm-scale-event");
const admWorkerNodes = document.getElementById("adm-worker-nodes");
const admNodesTbody = document.getElementById("adm-nodes-tbody");
const adminTbody = document.getElementById("admin-tbody");
const toggleAutoscaleBtn = document.getElementById("toggle-autoscale-btn");
const scaleUpBtn = document.getElementById("scale-up-btn");
const scaleDownBtn = document.getElementById("scale-down-btn");

const resultModal = document.getElementById("result-modal");
const modalTitle = document.getElementById("modal-title");
const modalBody = document.getElementById("modal-body");
const closeModalBtn = document.getElementById("close-modal-btn");

function updateProtocolBadge() {
    if (!protoBadge) return;
    const isHttps = window.location.protocol === "https:";
    protoBadge.textContent = isHttps ? "HTTPS (TLS)" : "HTTP";
}

function updateInstanceFromHeaders(response) {
    const instance = response.headers.get("X-Backend-Instance");
    if (instance && instanceBadge) {
        instanceBadge.textContent = instance;
        instanceBadge.classList.add("pulse");
        setTimeout(() => instanceBadge.classList.remove("pulse"), 250);
    }
}

function showAlert(message, type = "error") {
    alertBox.textContent = message;
    alertBox.className = `alert alert-${type}`;
    alertBox.classList.remove("hidden");
    setTimeout(() => alertBox.classList.add("hidden"), 5000);
}

async function apiFetch(url, options = {}) {
    const token = localStorage.getItem(TOKEN_KEY);
    const headers = new Headers(options.headers || {});
    if (token) {
        headers.set("Authorization", `Bearer ${token}`);
    }
    const response = await fetch(url, { ...options, headers });
    updateInstanceFromHeaders(response);
    return response;
}

async function pingLoadBalancer() {
    if (!instanceBadge) return;
    try {
        const res = await apiFetch("/api/health");
        const data = await res.json();
        if (data.instance && instanceBadge) {
            instanceBadge.textContent = data.instance;
        }
    } catch {
        if (instanceBadge) {
            instanceBadge.textContent = "offline";
        }
    }
}

function updateComplexityPreview() {
    const n = parseInt(rowsAInput.value, 10) || 0;
    const m = parseInt(colsAInput.value, 10) || 0;
    const k = parseInt(colsBInput.value, 10) || 0;
    const ops = n * m * k;
    complexityPreview.innerHTML = `Операцій множення: <strong>${ops.toLocaleString("uk-UA")}</strong> (Розмір матриці C: ${n} × ${k})`;
}

function setAuthTabs(mode) {
    if (mode === "login") {
        tabLogin.classList.add("active");
        tabRegister.classList.remove("active");
        loginForm.classList.remove("hidden");
        registerForm.classList.add("hidden");
    } else {
        tabRegister.classList.add("active");
        tabLogin.classList.remove("active");
        registerForm.classList.remove("hidden");
        loginForm.classList.add("hidden");
    }
}

async function checkSession() {
    const token = localStorage.getItem(TOKEN_KEY);
    if (!token) {
        showLoggedOut();
        return;
    }
    try {
        const res = await apiFetch("/api/auth/me");
        if (!res.ok) {
            localStorage.removeItem(TOKEN_KEY);
            showLoggedOut();
            return;
        }
        currentUser = await res.json();
        showLoggedIn();
    } catch {
        showLoggedOut();
    }
}

function showLoggedOut() {
    currentUser = null;
    userPanel.classList.add("hidden");
    authSection.classList.remove("hidden");
    dashboardSection.classList.add("hidden");
    if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
    }
}

function showLoggedIn() {
    userPanel.classList.remove("hidden");
    userDisplay.textContent = currentUser.username;
    if (currentUser.is_admin) {
        adminBadge.classList.remove("hidden");
        viewAdminBtn.classList.remove("hidden");
    } else {
        adminBadge.classList.add("hidden");
        viewAdminBtn.classList.add("hidden");
    }
    authSection.classList.add("hidden");
    dashboardSection.classList.remove("hidden");
    refreshData();
    if (!pollTimer) {
        pollTimer = setInterval(refreshData, 1200);
    }
}

async function refreshData() {
    if (!currentUser) return;
    await fetchUserTasks();
    if (currentUser.is_admin && currentView === "admin") {
        await fetchAdminOverview();
    }
}

async function fetchUserTasks() {
    try {
        const res = await apiFetch("/api/tasks?limit=40");
        if (!res.ok) return;
        const tasks = await res.json();
        cachedTasks = tasks;
        renderActiveTasks(tasks);
        renderHistoryTable(tasks);
    } catch {
        return;
    }
}

function renderActiveTasks(tasks) {
    const active = tasks.filter(
        (t) => t.status === "QUEUED" || t.status === "PROCESSING"
    );
    if (active.length === 0) {
        activeTasksContainer.innerHTML = `<p class="empty-state">Немає активних задач у виконанні</p>`;
        return;
    }

    activeTasksContainer.innerHTML = active
        .map((t) => {
            const queueHtml =
                t.status === "QUEUED" && t.queue_message
                    ? `<div class="queue-banner">${t.queue_message}</div>`
                    : "";
            return `
            <div class="task-item">
                <div class="task-item-top">
                    <div>
                        <strong>Задача #${t.id}</strong> (${t.rows_a}×${t.cols_a} × ${t.cols_a}×${t.cols_b})
                        <span class="status-pill status-${t.status}">${t.status}</span>
                    </div>
                    <button onclick="cancelUserTask(${t.id})">Скасувати</button>
                </div>
                <div class="progress-track">
                    <div class="progress-fill" style="width: ${t.progress}%"></div>
                </div>
                <div class="task-item-top">
                    <span class="hint">${t.current_step}</span>
                    <strong>${t.progress}%</strong>
                </div>
                ${queueHtml}
            </div>
        `;
        })
        .join("");
}

function renderHistoryTable(tasks) {
    if (tasks.length === 0) {
        historyTbody.innerHTML = `<tr><td colspan="7" class="empty-state">Історія задач порожня</td></tr>`;
        return;
    }

    historyTbody.innerHTML = tasks
        .map((t) => {
            const created = new Date(t.created_at).toLocaleTimeString("uk-UA");
            const execSec = t.execution_time_sec !== null ? `${t.execution_time_sec} с` : "—";
            let actionBtn = "";
            if (t.status === "COMPLETED") {
                actionBtn = `
                    <button onclick="openResultModal(${t.id})">Результат</button>
                    <button onclick="deleteUserTask(${t.id})">Видалити</button>
                `;
            } else if (t.status === "QUEUED" || t.status === "PROCESSING") {
                actionBtn = `<button onclick="cancelUserTask(${t.id})">Скасувати</button>`;
            } else {
                actionBtn = `<button onclick="deleteUserTask(${t.id})">Видалити</button>`;
            }

            return `
            <tr>
                <td>#${t.id}</td>
                <td>${t.rows_a}×${t.cols_a}×${t.cols_b}</td>
                <td><span class="status-pill status-${t.status}">${t.status}</span></td>
                <td><strong>${t.progress}%</strong> — ${t.current_step}</td>
                <td>${execSec}</td>
                <td>${created}</td>
                <td>${actionBtn}</td>
            </tr>
        `;
        })
        .join("");
}

async function fetchAdminOverview() {
    try {
        const res = await apiFetch("/api/admin/overview?limit=50");
        if (!res.ok) return;
        const data = await res.json();

        admLoad.textContent = `${data.cluster_load_percent}%`;
        admWorkersCap.textContent = `${data.worker_concurrency_limit} / ${data.max_worker_concurrency_limit}`;
        admCpu.textContent = `${data.cpu_usage_percent}%`;
        admRam.textContent = `${data.memory_usage_mb} МБ (${data.memory_usage_percent}%)`;
        admAvgTime.textContent = `${data.avg_execution_time_sec} с`;
        admActive.textContent = data.active_tasks_count;
        admQueued.textContent = data.queued_tasks_count;
        admCompleted.textContent = data.completed_tasks_count;
        admFailed.textContent = data.failed_or_timeout_count;
        if (admScaleEvent) {
            admScaleEvent.textContent = data.last_scale_event || "Базовий пул";
        }

        if (toggleAutoscaleBtn) {
            toggleAutoscaleBtn.textContent = `Автоскейлінг: ${data.autoscale_enabled ? "УВІМК" : "ВИМК"}`;
        }

        if (admWorkerNodes) {
            if (data.workers_online && data.workers_online.length > 0) {
                admWorkerNodes.textContent = data.workers_online.join(", ");
            } else {
                admWorkerNodes.textContent = "немає даних";
            }
        }

        if (admNodesTbody && data.nodes_telemetry) {
            admNodesTbody.innerHTML = data.nodes_telemetry
                .map((n) => {
                    const taskInfo = n.current_task_id
                        ? `Задача #${n.current_task_id} (${n.current_progress}%)`
                        : "Очікування";
                    return `
                    <tr>
                        <td><strong>${n.node_name}</strong></td>
                        <td>${n.role}</td>
                        <td><span class="status-pill status-${n.status === "BUSY" ? "PROCESSING" : "COMPLETED"}">${n.status}</span></td>
                        <td>${taskInfo}</td>
                        <td>${n.processed_count}</td>
                        <td>${n.load_percent}%</td>
                    </tr>
                `;
                })
                .join("");
        }

        adminTbody.innerHTML = data.tasks
            .map((t) => {
                const canCancel = t.status === "QUEUED" || t.status === "PROCESSING";
                const btn = canCancel
                    ? `<button onclick="adminCancelTask(${t.id})">Зупинити</button>`
                    : `<button onclick="adminDeleteTask(${t.id})">Видалити</button>`;
                return `
                <tr>
                    <td>#${t.id}</td>
                    <td><strong>${t.username}</strong></td>
                    <td>${t.rows_a}×${t.cols_a}×${t.cols_b}</td>
                    <td><span class="status-pill status-${t.status}">${t.status}</span></td>
                    <td>${t.progress}% (${t.current_step})</td>
                    <td>${t.worker_node || "—"}</td>
                    <td>${t.execution_time_sec !== null ? t.execution_time_sec + " с" : "—"}</td>
                    <td>${btn}</td>
                </tr>
            `;
            })
            .join("");
    } catch {
        return;
    }
}

window.deleteUserTask = async function (taskId) {
    const res = await apiFetch(`/api/tasks/${taskId}`, { method: "DELETE" });
    if (res.ok) {
        showAlert(`Задачу #${taskId} видалено з історії`, "success");
        await refreshData();
    } else {
        const err = await res.json();
        showAlert(err.detail || "Помилка видалення задачі");
    }
};

window.adminDeleteTask = async function (taskId) {
    const res = await apiFetch(`/api/admin/tasks/${taskId}`, { method: "DELETE" });
    if (res.ok) {
        showAlert(`Задачу #${taskId} видалено`, "success");
        await refreshData();
    } else {
        const err = await res.json();
        showAlert(err.detail || "Помилка видалення задачі");
    }
};

window.cancelUserTask = async function (taskId) {
    const res = await apiFetch(`/api/tasks/${taskId}/cancel`, { method: "POST" });
    if (res.ok) {
        showAlert(`Задачу #${taskId} скасовано`, "success");
        await refreshData();
    } else {
        const err = await res.json();
        showAlert(err.detail || "Помилка скасування задачі");
    }
};

window.adminCancelTask = async function (taskId) {
    const res = await apiFetch(`/api/admin/tasks/${taskId}/cancel`, { method: "POST" });
    if (res.ok) {
        showAlert(`Адміністратор зупинив задачу #${taskId}`, "success");
        await refreshData();
    } else {
        const err = await res.json();
        showAlert(err.detail || "Помилка зупинки задачі");
    }
};

window.openResultModal = function (taskId) {
    const task = cachedTasks.find((t) => t.id === taskId);
    if (!task || !task.result_summary) return;
    const s = task.result_summary;
    modalTitle.textContent = `Результат задачі #${task.id} (${s.dimensions_result[0]} × ${s.dimensions_result[1]})`;

    const previewRows = (s.preview_top_left_5x5 || [])
        .map((row) => `<tr>${row.map((v) => `<td>${v}</td>`).join("")}</tr>`)
        .join("");

    modalBody.innerHTML = `
        <div class="stats-row">
            <div>Норма Фробеніуса: <strong>${s.frobenius_norm}</strong></div>
            <div>Сума елементів: <strong>${s.total_sum}</strong></div>
            <div>Мін / Макс: <strong>${s.min_element} / ${s.max_element}</strong></div>
        </div>
        <p class="hint">Прев'ю верхнього лівого кута матриці C (5 × 5):</p>
        <table class="matrix-preview">
            <tbody>${previewRows}</tbody>
        </table>
    `;
    resultModal.classList.remove("hidden");
};

tabLogin.addEventListener("click", () => setAuthTabs("login"));
tabRegister.addEventListener("click", () => setAuthTabs("register"));

loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const formData = new URLSearchParams();
    formData.append("username", document.getElementById("login-username").value.trim());
    formData.append("password", document.getElementById("login-password").value);

    const res = await apiFetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: formData,
    });

    if (!res.ok) {
        const err = await res.json();
        showAlert(err.detail || "Невірний логін або пароль");
        return;
    }

    const data = await res.json();
    localStorage.setItem(TOKEN_KEY, data.access_token);
    await checkSession();
});

registerForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
        username: document.getElementById("reg-username").value.trim(),
        email: document.getElementById("reg-email").value.trim(),
        password: document.getElementById("reg-password").value,
    };

    const res = await apiFetch("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });

    if (!res.ok) {
        const err = await res.json();
        const detail = Array.isArray(err.detail)
            ? err.detail.map((d) => d.msg).join("; ")
            : err.detail;
        showAlert(detail || "Помилка реєстрації");
        return;
    }

    showAlert("Реєстрація успішна! Тепер увійдіть у свій акаунт.", "success");
    setAuthTabs("login");
});

logoutBtn.addEventListener("click", () => {
    localStorage.removeItem(TOKEN_KEY);
    showLoggedOut();
});

document.querySelectorAll(".btn-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
        rowsAInput.value = btn.dataset.n;
        colsAInput.value = btn.dataset.m;
        colsBInput.value = btn.dataset.k;
        updateComplexityPreview();
    });
});

[rowsAInput, colsAInput, colsBInput].forEach((inp) =>
    inp.addEventListener("input", updateComplexityPreview)
);

taskForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const n = parseInt(rowsAInput.value, 10);
    const m = parseInt(colsAInput.value, 10);
    const k = parseInt(colsBInput.value, 10);
    const minVal = parseFloat(minValInput.value);
    const maxVal = parseFloat(maxValInput.value);

    if (n > 2000 || m > 2000 || k > 2000 || n < 2 || m < 2 || k < 2) {
        showAlert("Розмірність матриць повинна бути в межах від 2 до 2000!");
        return;
    }
    if (minVal >= maxVal) {
        showAlert("Мінімальне значення має бути меншим за максимальне!");
        return;
    }

    const payload = {
        rows_a: n,
        cols_a: m,
        cols_b: k,
        min_val: minVal,
        max_val: maxVal,
        random_seed: seedInput.value ? parseInt(seedInput.value, 10) : null,
    };

    const res = await apiFetch("/api/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });

    if (!res.ok) {
        const err = await res.json();
        const detail = Array.isArray(err.detail)
            ? err.detail.map((d) => d.msg).join("; ")
            : err.detail;
        showAlert(detail || "Не вдалося створити задачу");
        return;
    }

    const created = await res.json();
    if (created.queue_position && created.queue_position > 0) {
        showAlert(created.queue_message, "success");
    } else {
        showAlert(`Задачу #${created.id} запущено на виконання!`, "success");
    }
    await refreshData();
});

viewClientBtn.addEventListener("click", () => {
    currentView = "client";
    viewClientBtn.classList.add("active");
    viewAdminBtn.classList.remove("active");
    clientView.classList.remove("hidden");
    adminView.classList.add("hidden");
});

viewAdminBtn.addEventListener("click", () => {
    currentView = "admin";
    viewAdminBtn.classList.add("active");
    viewClientBtn.classList.remove("active");
    adminView.classList.remove("hidden");
    clientView.classList.add("hidden");
    fetchAdminOverview();
});

if (toggleAutoscaleBtn) {
    toggleAutoscaleBtn.addEventListener("click", async () => {
        const res = await apiFetch("/api/admin/scale", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action: "toggle_autoscale", step: 1 }),
        });
        const data = await res.json();
        if (res.ok) {
            showAlert(data.message, "success");
            fetchAdminOverview();
        }
    });
}

scaleUpBtn.addEventListener("click", async () => {
    const res = await apiFetch("/api/admin/scale", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "scale_up", step: 1 }),
    });
    const data = await res.json();
    if (res.ok) {
        showAlert(data.message, "success");
        fetchAdminOverview();
    } else {
        showAlert(data.detail || "Не вдалося масштабувати пул");
    }
});

scaleDownBtn.addEventListener("click", async () => {
    const res = await apiFetch("/api/admin/scale", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "scale_down", step: 1 }),
    });
    const data = await res.json();
    if (res.ok) {
        showAlert(data.message, "success");
        fetchAdminOverview();
    } else {
        showAlert(data.detail || "Не вдалося зменшити пул");
    }
});

const clearHistoryBtn = document.getElementById("clear-history-btn");
const adminClearHistoryBtn = document.getElementById("admin-clear-history-btn");

if (clearHistoryBtn) {
    clearHistoryBtn.addEventListener("click", async () => {
        if (!confirm("Ви впевнені, що хочете очистити свою історію задач?")) return;
        const res = await apiFetch("/api/tasks", { method: "DELETE" });
        if (res.ok) {
            showAlert("Історію задач очищено", "success");
            await refreshData();
        } else {
            const err = await res.json();
            showAlert(err.detail || "Не вдалося очистити історію");
        }
    });
}

if (adminClearHistoryBtn) {
    adminClearHistoryBtn.addEventListener("click", async () => {
        if (!confirm("Ви впевнені, що хочете очистити ВСЮ історію задач кластера?")) return;
        const res = await apiFetch("/api/admin/tasks", { method: "DELETE" });
        if (res.ok) {
            showAlert("Усю історію кластера очищено", "success");
            await refreshData();
        } else {
            const err = await res.json();
            showAlert(err.detail || "Не вдалося очистити історію");
        }
    });
}

if (pingLbBtn) pingLbBtn.addEventListener("click", pingLoadBalancer);
refreshHistoryBtn.addEventListener("click", fetchUserTasks);
closeModalBtn.addEventListener("click", () => resultModal.classList.add("hidden"));

updateProtocolBadge();
updateComplexityPreview();
checkSession();
