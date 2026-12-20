/**
 * LifePilot AI 2.0 — Vanilla JavaScript SPA Controller
 *
 * - Zero external JS dependencies (inline SVG charts built directly).
 * - Connects every control to real Flask/SQLite APIs (no fake data, no polling).
 * - Theme persisted in localStorage with zero-flash head loader.
 * - XSS-safe HTML escaping for all user and AI generated strings.
 */

const THEME_KEY = "lifepilot_theme";
const VIEW_TITLES = {
  overview: "Overview",
  assistant: "AI Assistant",
  tasks: "My Tasks",
  planner: "Study Planner",
  analytics: "Analytics",
  settings: "Settings",
};

const WELCOME_MSG =
  "Hi! I'm **LifePilot AI 2.0**, your personal productivity and study-management agent.\n\n" +
  "I use real Python tools backed by SQLite to manage your tasks, build validated study plans, and track your productivity streaks.\n" +
  "- Add, edit, filter, reschedule, or delete tasks.\n" +
  "- Generate non-overlapping study plans for any date.\n" +
  "- Check your weekly productivity, completed history, and streak.";

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------
let activeView = "overview";
let activePeriod = "week";
let chatLoaded = false;
let isSending = false;
let searchTimer = null;

// ---------------------------------------------------------------------------
// Utilities
// ---------------------------------------------------------------------------
function escapeHtml(value) {
  const map = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  return String(value ?? "").replace(/[&<>"']/g, (ch) => map[ch]);
}

function formatInlineMarkdown(text) {
  return text
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}

function renderMarkdown(rawText) {
  const escaped = escapeHtml(rawText);
  const lines = escaped.split(/\r?\n/);
  const parts = [];
  let inUl = false;
  let inOl = false;

  const close = () => {
    if (inUl) { parts.push("</ul>"); inUl = false; }
    if (inOl) { parts.push("</ol>"); inOl = false; }
  };

  for (const line of lines) {
    const trimmed = line.trim();
    const ul = trimmed.match(/^[-*]\s+(.+)/);
    const ol = trimmed.match(/^\d+\.\s+(.+)/);
    if (!trimmed) { close(); continue; }
    if (ul) {
      if (inOl) { parts.push("</ol>"); inOl = false; }
      if (!inUl) { parts.push("<ul>"); inUl = true; }
      parts.push(`<li>${formatInlineMarkdown(ul[1])}</li>`);
    } else if (ol) {
      if (inUl) { parts.push("</ul>"); inUl = false; }
      if (!inOl) { parts.push("<ol>"); inOl = true; }
      parts.push(`<li>${formatInlineMarkdown(ol[1])}</li>`);
    } else {
      close();
      parts.push(`<p>${formatInlineMarkdown(trimmed)}</p>`);
    }
  }
  close();
  return parts.join("") || `<p>${escaped}</p>`;
}

function todayISO() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function tomorrowISO() {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

async function apiFetch(url, options = {}) {
  const opts = { headers: { "Content-Type": "application/json" }, ...options };
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  return { ok: res.ok, status: res.status, data };
}

let toastTimer = null;
function showToast(message, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.className = isError ? "toast show error" : "toast show";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = "toast"; }, 3000);
}

function setStatus(state, label) {
  const pill = document.getElementById("statusPill");
  pill.className = "status-pill" + (state ? ` ${state}` : "");
  document.getElementById("statusText").textContent = label;
}

// ---------------------------------------------------------------------------
// Theme
// ---------------------------------------------------------------------------
function applyTheme(theme) {
  const next = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", next);
  try { localStorage.setItem(THEME_KEY, next); } catch {}
  document.getElementById("themeIcon").innerHTML = next === "dark" ? "&#9728;" : "&#9790;";
  document.getElementById("themeLabel").textContent = next === "dark" ? "Light mode" : "Dark mode";
}

function toggleTheme() {
  const current = document.documentElement.getAttribute("data-theme");
  applyTheme(current === "dark" ? "light" : "dark");
}

// ---------------------------------------------------------------------------
// Navigation
// ---------------------------------------------------------------------------
function switchView(viewName) {
  if (!VIEW_TITLES[viewName]) return;
  activeView = viewName;

  document.querySelectorAll(".view").forEach((el) => el.classList.remove("active"));
  document.getElementById(`view-${viewName}`).classList.add("active");

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });

  document.getElementById("pageTitle").textContent = VIEW_TITLES[viewName];
  document.getElementById("sidebar").classList.remove("open");
  document.getElementById("sidebarBackdrop").classList.remove("open");

  if (viewName === "overview") loadOverview();
  else if (viewName === "assistant" && !chatLoaded) loadChatHistory();
  else if (viewName === "tasks") loadTasks();
  else if (viewName === "planner") loadPlans();
  else if (viewName === "analytics") loadAnalytics(activePeriod);
}

// ---------------------------------------------------------------------------
// View 1: Overview
// ---------------------------------------------------------------------------
async function loadOverview() {
  const [statsRes, tasksRes, planRes] = await Promise.all([
    apiFetch("/api/stats?period=week"),
    apiFetch("/api/tasks?status=pending&sort=due_date&order=asc&limit=5"),
    apiFetch(`/api/plans/${todayISO()}`),
  ]);

  if (statsRes.ok) {
    const s = statsRes.data;
    document.getElementById("ovCompletion").textContent = `${s.completion_percentage}%`;
    document.getElementById("ovProgressBar").style.width = `${Math.min(100, s.completion_percentage)}%`;
    document.getElementById("ovPending").textContent = s.pending_tasks;
    document.getElementById("ovOverdueSub").textContent = `${s.overdue_tasks} overdue`;
    document.getElementById("ovStreak").textContent = `${s.current_streak} ${s.current_streak === 1 ? "day" : "days"}`;
    document.getElementById("ovLongestSub").textContent = `Best: ${s.longest_streak} ${s.longest_streak === 1 ? "day" : "days"}`;
    document.getElementById("ovCompletedToday").textContent = s.completed_today;
    document.getElementById("ovTotalSub").textContent = `${s.total_tasks} total tasks`;
    document.getElementById("sidebarStreakText").textContent = `${s.current_streak} day streak`;
  }

  const pendingList = document.getElementById("ovPendingList");
  const deadlinesList = document.getElementById("ovDeadlinesList");
  if (tasksRes.ok) {
    const items = tasksRes.data.tasks || [];
    if (items.length === 0) {
      pendingList.innerHTML = '<li class="empty-state">No pending tasks. You\'re all caught up!</li>';
    } else {
      pendingList.innerHTML = items.map((t) => `
        <li class="compact-item">
          <div class="compact-item-main">
            <input type="checkbox" class="task-check" data-ov-complete="${t.id}" aria-label="Complete ${escapeHtml(t.title)}" />
            <span class="compact-title">${escapeHtml(t.title)}</span>
          </div>
          <div class="task-meta" style="margin-top:0">
            <span class="badge badge-${escapeHtml(t.priority)}">${escapeHtml(t.priority)}</span>
            ${t.is_overdue ? '<span class="badge badge-overdue">Overdue</span>' : ""}
          </div>
        </li>
      `).join("");

      pendingList.querySelectorAll("[data-ov-complete]").forEach((cb) => {
        cb.addEventListener("change", async () => {
          const r = await apiFetch(`/api/tasks/${cb.dataset.ovComplete}`, {
            method: "PUT",
            body: JSON.stringify({ status: "completed" }),
          });
          if (r.ok) { showToast("Task completed!"); loadOverview(); }
          else showToast(r.data.error || "Could not update task.", true);
        });
      });
    }

    const withDates = items.filter((t) => t.due_date);
    if (withDates.length === 0) {
      deadlinesList.innerHTML = '<li class="empty-state">No upcoming deadlines scheduled.</li>';
    } else {
      deadlinesList.innerHTML = withDates.map((t) => `
        <li class="compact-item">
          <span class="compact-title">${escapeHtml(t.title)}</span>
          <span class="badge ${t.is_overdue ? "badge-overdue" : "badge-cat"}">${escapeHtml(t.due_date)}</span>
        </li>
      `).join("");
    }
  }

  const planBox = document.getElementById("ovTodayPlan");
  if (planRes.ok && planRes.data.plan) {
    const p = planRes.data.plan;
    planBox.innerHTML = p.items.slice(0, 6).map((item) => `
      <div class="plan-item-row ${item.subject === "Short Break" ? "is-break" : ""} ${item.status === "completed" ? "done" : ""}">
        <span class="plan-time">${escapeHtml(item.start_time)}–${escapeHtml(item.end_time)}</span>
        <span class="plan-subj">${escapeHtml(item.subject)}</span>
        <span class="badge ${item.status === "completed" ? "badge-done" : "badge-cat"}">${escapeHtml(item.status)}</span>
      </div>
    `).join("");
  } else {
    planBox.innerHTML = '<p class="empty-state">No study plan saved for today yet.</p>';
  }
}

// ---------------------------------------------------------------------------
// View 2: AI Assistant (SQLite persistent session memory)
// ---------------------------------------------------------------------------
function appendChatBubble(role, text, toolsUsed = []) {
  const container = document.getElementById("chatMessages");
  const row = document.createElement("div");
  row.className = `message-row ${role}`;

  const avatar = document.createElement("div");
  avatar.className = "avatar";
  avatar.textContent = role === "user" ? "You" : role === "error" ? "!" : "LP";

  const wrap = document.createElement("div");
  wrap.className = "bubble-wrap";

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  if (role === "user") bubble.textContent = text;
  else bubble.innerHTML = renderMarkdown(text);
  wrap.appendChild(bubble);

  if (role === "model" && Array.isArray(toolsUsed) && toolsUsed.length > 0) {
    const strip = document.createElement("div");
    strip.className = "tools-used";
    [...new Set(toolsUsed)].forEach((name) => {
      const b = document.createElement("span");
      b.className = "tool-badge";
      b.textContent = `Tool: ${name}`;
      strip.appendChild(b);
    });
    wrap.appendChild(strip);
  }

  row.appendChild(avatar);
  row.appendChild(wrap);
  container.appendChild(row);
  container.scrollTop = container.scrollHeight;
}

async function loadChatHistory() {
  const container = document.getElementById("chatMessages");
  container.innerHTML = "";
  appendChatBubble("model", WELCOME_MSG);
  const res = await apiFetch("/api/chat/history");
  if (res.ok && Array.isArray(res.data.history)) {
    res.data.history.forEach((m) => appendChatBubble(m.role, m.text));
  }
  chatLoaded = true;
}

async function sendChatMessage(raw) {
  const message = (raw || "").trim();
  if (!message || isSending) return;

  isSending = true;
  document.getElementById("sendBtn").disabled = true;
  document.getElementById("messageInput").disabled = true;
  setStatus("thinking", "Thinking...");

  appendChatBubble("user", message);
  const input = document.getElementById("messageInput");
  input.value = "";
  input.style.height = "auto";

  const loading = document.createElement("div");
  loading.className = "message-row model";
  loading.id = "chatLoading";
  loading.innerHTML = '<div class="avatar">LP</div><div class="bubble-wrap"><div class="bubble"><span class="typing-dots"><span></span><span></span><span></span></span></div></div>';
  const box = document.getElementById("chatMessages");
  box.appendChild(loading);
  box.scrollTop = box.scrollHeight;

  try {
    const res = await apiFetch("/chat", { method: "POST", body: JSON.stringify({ message }) });
    loading.remove();
    if (!res.ok) {
      appendChatBubble("error", res.data.error || "Something went wrong.");
      setStatus("error", "Error");
    } else {
      appendChatBubble("model", res.data.reply || "Done.", res.data.tools_used || []);
      setStatus("", "Ready");
      // Refresh sidebar streak badge silently after potential task tool calls.
      if (Array.isArray(res.data.tools_used) && res.data.tools_used.length > 0) {
        apiFetch("/api/streak").then((sr) => {
          if (sr.ok) document.getElementById("sidebarStreakText").textContent = `${sr.data.current_streak} day streak`;
        });
      }
    }
  } catch {
    loading.remove();
    appendChatBubble("error", "Could not connect to the Flask server.");
    setStatus("error", "Offline");
  } finally {
    isSending = false;
    document.getElementById("sendBtn").disabled = false;
    input.disabled = false;
    input.focus();
  }
}

async function resetConversation() {
  if (!confirm("Reset conversation history for this session? Your tasks and study plans will NOT be deleted.")) return;
  const res = await apiFetch("/api/chat/reset", { method: "POST" });
  if (res.ok) {
    chatLoaded = false;
    await loadChatHistory();
    showToast("Started a new chat session.");
  } else {
    showToast(res.data.error || "Could not reset chat.", true);
  }
}

// ---------------------------------------------------------------------------
// View 3: My Tasks (Full CRUD + Search + Filter + Sort)
// ---------------------------------------------------------------------------
function clearTaskForm() {
  document.getElementById("editTaskId").value = "";
  document.getElementById("taskTitleInput").value = "";
  document.getElementById("taskDescInput").value = "";
  document.getElementById("taskPriorityInput").value = "medium";
  document.getElementById("taskCategoryInput").value = "general";
  document.getElementById("taskDueInput").value = "";
  document.getElementById("taskFormTitle").textContent = "Add New Task";
  document.getElementById("taskSubmitBtn").textContent = "Add Task";
  document.getElementById("cancelEditBtn").classList.add("hidden");
}

function populateTaskForm(task) {
  document.getElementById("editTaskId").value = task.id;
  document.getElementById("taskTitleInput").value = task.title;
  document.getElementById("taskDescInput").value = task.description || "";
  document.getElementById("taskPriorityInput").value = task.priority;
  document.getElementById("taskCategoryInput").value = task.category || "general";
  document.getElementById("taskDueInput").value = task.due_date || "";
  document.getElementById("taskFormTitle").textContent = `Edit Task #${task.id}`;
  document.getElementById("taskSubmitBtn").textContent = "Save Changes";
  document.getElementById("cancelEditBtn").classList.remove("hidden");
  document.getElementById("taskTitleInput").focus();
}

async function loadTasks() {
  const search = document.getElementById("taskSearch").value.trim();
  const status = document.getElementById("filterStatus").value;
  const priority = document.getElementById("filterPriority").value;
  const category = document.getElementById("filterCategory").value;
  const overdue = document.getElementById("filterOverdue").checked;
  const [sort, order] = document.getElementById("sortTasks").value.split(":");

  const params = new URLSearchParams({ status, priority, category, sort, order });
  if (search) params.set("search", search);
  if (overdue) params.set("overdue", "1");

  const res = await apiFetch(`/api/tasks?${params.toString()}`);
  const listEl = document.getElementById("tasksFullList");
  if (!res.ok) {
    showToast(res.data.error || "Could not load tasks.", true);
    return;
  }

  // Update category dropdown options cleanly while preserving selection.
  const catSel = document.getElementById("filterCategory");
  const prevCat = catSel.value;
  const cats = res.data.categories || [];
  catSel.innerHTML = '<option value="all">All Categories</option>' +
    cats.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("");
  if (cats.includes(prevCat) || prevCat === "all") catSel.value = prevCat;

  const tasks = res.data.tasks || [];
  document.getElementById("tasksResultCount").textContent = `${tasks.length} ${tasks.length === 1 ? "task" : "tasks"}`;

  if (tasks.length === 0) {
    listEl.innerHTML = '<li class="empty-state">No tasks match your filters.</li>';
    return;
  }

  listEl.innerHTML = tasks.map((t) => `
    <li class="task-row ${t.completed ? "completed" : ""}">
      <div class="task-row-left">
        <input type="checkbox" class="task-check" ${t.completed ? "checked" : ""} data-toggle-task="${t.id}" aria-label="Toggle ${escapeHtml(t.title)}" />
        <div>
          <div class="task-row-title">#${t.id} &middot; ${escapeHtml(t.title)}</div>
          ${t.description ? `<div class="task-row-desc">${escapeHtml(t.description)}</div>` : ""}
          <div class="task-meta">
            <span class="badge badge-${escapeHtml(t.priority)}">${escapeHtml(t.priority)}</span>
            <span class="badge badge-cat">${escapeHtml(t.category)}</span>
            ${t.due_date ? `<span class="badge ${t.is_overdue ? "badge-overdue" : "badge-done"}">${t.is_overdue ? "Overdue: " : "Due: "}${escapeHtml(t.due_date)}</span>` : ""}
          </div>
        </div>
      </div>
      <div class="task-actions">
        <button type="button" class="btn-outline btn-sm" data-edit-task="${t.id}">Edit</button>
        <button type="button" class="btn-danger btn-sm" data-delete-task="${t.id}">Delete</button>
      </div>
    </li>
  `).join("");

  const taskMap = Object.fromEntries(tasks.map((t) => [String(t.id), t]));
  listEl.querySelectorAll("[data-toggle-task]").forEach((cb) => {
    cb.addEventListener("change", async () => {
      const nextStatus = cb.checked ? "completed" : "pending";
      const r = await apiFetch(`/api/tasks/${cb.dataset.toggleTask}`, {
        method: "PUT",
        body: JSON.stringify({ status: nextStatus }),
      });
      if (r.ok) {
        showToast(nextStatus === "completed" ? "Task completed!" : "Task reopened.");
        loadTasks();
      } else showToast(r.data.error || "Update failed.", true);
    });
  });

  listEl.querySelectorAll("[data-edit-task]").forEach((btn) => {
    btn.addEventListener("click", () => populateTaskForm(taskMap[btn.dataset.editTask]));
  });

  listEl.querySelectorAll("[data-delete-task]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.deleteTask;
      if (!confirm(`Delete task #${id}?`)) return;
      const r = await apiFetch(`/api/tasks/${id}`, { method: "DELETE" });
      if (r.ok) { showToast("Task deleted."); loadTasks(); }
      else showToast(r.data.error || "Delete failed.", true);
    });
  });
}

// ---------------------------------------------------------------------------
// View 4: Study Planner
// ---------------------------------------------------------------------------
function addSubjectRow(name = "", priority = "medium") {
  const container = document.getElementById("subjectsContainer");
  const row = document.createElement("div");
  row.className = "subject-row";
  row.innerHTML = `
    <input type="text" class="subj-name" placeholder="Subject (e.g. Python, DBMS)" value="${escapeHtml(name)}" maxlength="80" required />
    <select class="subj-prio">
      <option value="high" ${priority === "high" ? "selected" : ""}>High</option>
      <option value="medium" ${priority === "medium" ? "selected" : ""}>Medium</option>
      <option value="low" ${priority === "low" ? "selected" : ""}>Low</option>
    </select>
    <button type="button" class="btn-danger btn-sm remove-subj" title="Remove subject">&times;</button>
  `;
  row.querySelector(".remove-subj").addEventListener("click", () => {
    if (container.children.length > 1) row.remove();
  });
  container.appendChild(row);
}

async function loadPlans() {
  const res = await apiFetch("/api/plans");
  const box = document.getElementById("savedPlansList");
  if (!res.ok) {
    showToast(res.data.error || "Could not load plans.", true);
    return;
  }
  const plans = res.data.plans || [];
  document.getElementById("plansCount").textContent = `${plans.length} ${plans.length === 1 ? "plan" : "plans"}`;
  if (plans.length === 0) {
    box.innerHTML = '<p class="empty-state">No study plans saved yet. Create one on the left!</p>';
    return;
  }

  box.innerHTML = plans.map((plan) => `
    <div class="plan-card">
      <div class="plan-card-head">
        <div>
          <h4>${escapeHtml(plan.title)}</h4>
          <span class="muted">${escapeHtml(plan.plan_date)} &middot; ${plan.total_hours}h &middot; ${plan.completed_sessions}/${plan.study_sessions} sessions done</span>
        </div>
        <button type="button" class="btn-danger btn-sm" data-del-plan="${plan.id}">Delete</button>
      </div>
      ${plan.items.map((item) => `
        <div class="plan-item-row ${item.subject === "Short Break" ? "is-break" : ""} ${item.status === "completed" ? "done" : ""}">
          <input type="checkbox" class="task-check" ${item.status === "completed" ? "checked" : ""} data-item-toggle="${item.id}" aria-label="Complete session ${escapeHtml(item.subject)}" />
          <div>
            <div class="plan-subj">${escapeHtml(item.subject)}</div>
            <div class="plan-desc">${escapeHtml(item.description)}</div>
          </div>
          <span class="plan-time">${escapeHtml(item.start_time)}–${escapeHtml(item.end_time)}</span>
          <div class="plan-resched">
            <input type="time" value="${escapeHtml(item.start_time)}" data-start="${item.id}" aria-label="Start time" />
            <input type="time" value="${escapeHtml(item.end_time)}" data-end="${item.id}" aria-label="End time" />
            <button type="button" class="btn-outline btn-sm" data-save-item="${item.id}">Move</button>
          </div>
        </div>
      `).join("")}
    </div>
  `).join("");

  box.querySelectorAll("[data-del-plan]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("Delete this saved study plan?")) return;
      const r = await apiFetch(`/api/plans/${btn.dataset.delPlan}`, { method: "DELETE" });
      if (r.ok) { showToast("Study plan deleted."); loadPlans(); }
      else showToast(r.data.error || "Could not delete plan.", true);
    });
  });

  box.querySelectorAll("[data-item-toggle]").forEach((cb) => {
    cb.addEventListener("change", async () => {
      const r = await apiFetch(`/api/plans/items/${cb.dataset.itemToggle}`, {
        method: "PUT",
        body: JSON.stringify({ status: cb.checked ? "completed" : "pending" }),
      });
      if (r.ok) loadPlans();
      else showToast(r.data.error || "Could not update session.", true);
    });
  });

  box.querySelectorAll("[data-save-item]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.saveItem;
      const start_time = box.querySelector(`[data-start="${id}"]`).value;
      const end_time = box.querySelector(`[data-end="${id}"]`).value;
      const r = await apiFetch(`/api/plans/items/${id}`, {
        method: "PUT",
        body: JSON.stringify({ start_time, end_time }),
      });
      if (r.ok) { showToast("Session rescheduled."); loadPlans(); }
      else showToast(r.data.error || "Overlap or invalid time.", true);
    });
  });
}

async function submitPlan(replaceExisting = false) {
  const date = document.getElementById("planDate").value;
  const available_hours = Number(document.getElementById("planHours").value);
  const preferences = document.getElementById("planPref").value;
  const start_time = document.getElementById("planStartTime").value || null;
  const use_ai = document.getElementById("planUseAi").checked;

  const subjects = [];
  const priorities = {};
  document.querySelectorAll("#subjectsContainer .subject-row").forEach((row) => {
    const name = row.querySelector(".subj-name").value.trim();
    const prio = row.querySelector(".subj-prio").value;
    if (name) {
      subjects.push(name);
      priorities[name] = prio;
    }
  });

  const btn = document.getElementById("generatePlanBtn");
  btn.disabled = true;
  btn.textContent = use_ai ? "Generating with Gemini..." : "Saving...";

  try {
    const res = await apiFetch("/api/plans", {
      method: "POST",
      body: JSON.stringify({
        date,
        available_hours,
        subjects,
        priorities,
        preferences,
        start_time,
        replace_existing: replaceExisting,
        use_ai,
      }),
    });
    if (res.status === 409 && !replaceExisting) {
      if (confirm(`${res.data.error}\n\nReplace the existing plan for ${date}?`)) {
        await submitPlan(true);
      }
      return;
    }
    if (!res.ok) {
      showToast(res.data.error || "Could not create plan.", true);
      return;
    }
    showToast(`Saved study plan for ${date}!`);
    loadPlans();
  } finally {
    btn.disabled = false;
    btn.textContent = "Generate & Save Plan";
  }
}

// ---------------------------------------------------------------------------
// View 5: Analytics & Zero-Dependency Inline SVG Charts
// ---------------------------------------------------------------------------
function renderBarChartSVG(series) {
  const width = 520;
  const height = 210;
  const pad = { top: 20, right: 16, bottom: 32, left: 30 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;
  const maxVal = Math.max(1, ...series.map((d) => d.count));
  const step = innerW / Math.max(1, series.length);
  const barW = Math.min(38, step * 0.62);

  const bars = series.map((d, i) => {
    const x = pad.left + i * step + (step - barW) / 2;
    const h = (d.count / maxVal) * innerH;
    const y = pad.top + innerH - h;
    return `
      <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="6" fill="var(--accent)" opacity="${d.count > 0 ? "0.95" : "0.18"}" />
      <text x="${(x + barW / 2).toFixed(1)}" y="${(y - 5).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="600" fill="var(--text-main)">${d.count}</text>
      <text x="${(x + barW / 2).toFixed(1)}" y="${height - 10}" text-anchor="middle" font-size="11" fill="var(--text-muted)">${escapeHtml(d.label)}</text>
    `;
  }).join("");

  return `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Daily completed tasks bar chart">
    <line x1="${pad.left}" y1="${pad.top + innerH}" x2="${width - pad.right}" y2="${pad.top + innerH}" stroke="var(--border)" stroke-width="1.5" />
    ${bars}
  </svg>`;
}

function renderDonutSVG(completed, pending) {
  const total = completed + pending;
  const size = 156;
  const r = 56;
  const circ = 2 * Math.PI * r;
  const compLen = total > 0 ? (completed / total) * circ : 0;
  const pct = total > 0 ? Math.round((completed / total) * 100) : 0;

  return `
    <svg viewBox="0 0 ${size} ${size}" style="width:156px;height:156px" role="img" aria-label="Completed versus pending tasks donut chart">
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="var(--bg-subtle)" stroke-width="18" />
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="var(--accent)" stroke-width="18"
        stroke-dasharray="${compLen.toFixed(1)} ${circ.toFixed(1)}" stroke-linecap="round"
        transform="rotate(-90 ${size / 2} ${size / 2})" />
      <text x="${size / 2}" y="${size / 2 + 6}" text-anchor="middle" font-size="22" font-weight="800" fill="var(--navy)">${pct}%</text>
    </svg>
    <div class="donut-legend">
      <div class="legend-row"><span class="legend-swatch" style="background:var(--accent)"></span><span>Completed: <strong>${completed}</strong></span></div>
      <div class="legend-row"><span class="legend-swatch" style="background:var(--border)"></span><span>Pending: <strong>${pending}</strong></span></div>
    </div>
  `;
}

function renderTrendSVG(series) {
  const width = 760;
  const height = 190;
  const pad = { top: 18, right: 16, bottom: 28, left: 32 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;
  const maxVal = Math.max(1, ...series.map((d) => d.count));

  const coords = series.map((d, i) => {
    const x = pad.left + (series.length === 1 ? innerW / 2 : (i / (series.length - 1)) * innerW);
    const y = pad.top + innerH - (d.count / maxVal) * innerH;
    return { x, y, d };
  });

  const linePath = coords.map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
  const areaPath = `${linePath} L${coords[coords.length - 1].x.toFixed(1)},${pad.top + innerH} L${coords[0].x.toFixed(1)},${pad.top + innerH} Z`;
  const labels = coords.filter((_, i) => i === 0 || i === 9 || i === 19 || i === coords.length - 1)
    .map((c) => `<text x="${c.x.toFixed(1)}" y="${height - 8}" text-anchor="middle" font-size="11" fill="var(--text-muted)">${escapeHtml(c.d.label)}</text>`).join("");

  return `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="30-day productivity trend line chart">
    <line x1="${pad.left}" y1="${pad.top + innerH}" x2="${width - pad.right}" y2="${pad.top + innerH}" stroke="var(--border)" stroke-width="1.5" />
    <path d="${areaPath}" fill="var(--accent)" opacity="0.14" />
    <path d="${linePath}" fill="none" stroke="var(--accent)" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" />
    ${coords.filter((c) => c.d.count > 0).map((c) => `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="3.5" fill="var(--accent)" />`).join("")}
    ${labels}
  </svg>`;
}

async function loadAnalytics(period = "week") {
  activePeriod = period;
  document.querySelectorAll(".pill-btn").forEach((b) => b.classList.toggle("active", b.dataset.period === period));

  const [statsRes, compRes] = await Promise.all([
    apiFetch(`/api/stats?period=${period}`),
    apiFetch(`/api/analytics/completed?period=${period}`),
  ]);
  if (!statsRes.ok) { showToast(statsRes.data.error || "Could not load analytics.", true); return; }

  const s = statsRes.data;
  document.getElementById("anTotal").textContent = s.total_tasks;
  document.getElementById("anRate").textContent = `${s.completion_percentage}% completed`;
  document.getElementById("anPeriodDone").textContent = s.completed_in_period;
  document.getElementById("anDoneAll").textContent = `${s.completed_tasks} total done`;
  document.getElementById("anPending").textContent = s.pending_tasks;
  document.getElementById("anOverdue").textContent = `${s.overdue_tasks} overdue`;
  document.getElementById("anCurrentStreak").textContent = `${s.current_streak} ${s.current_streak === 1 ? "day" : "days"}`;
  document.getElementById("anLongestStreak").textContent = `Longest: ${s.longest_streak} ${s.longest_streak === 1 ? "day" : "days"}`;
  document.getElementById("streakRuleNote").textContent = `Streak rule: ${s.streak_rule}`;
  document.getElementById("sidebarStreakText").textContent = `${s.current_streak} day streak`;

  document.getElementById("chartDailyBars").innerHTML = renderBarChartSVG(s.daily_series || []);
  document.getElementById("chartDonut").innerHTML = renderDonutSVG(s.completed_tasks, s.pending_tasks);
  document.getElementById("chartTrendLine").innerHTML = renderTrendSVG(s.monthly_trend || []);

  const catBox = document.getElementById("anCategories");
  const cats = s.by_category || [];
  if (cats.length === 0) {
    catBox.innerHTML = '<p class="empty-state">No task categories yet.</p>';
  } else {
    const maxCat = Math.max(1, ...cats.map((c) => c.count));
    catBox.innerHTML = cats.map((c) => `
      <div class="cat-bar-row">
        <div class="cat-bar-top"><span>${escapeHtml(c.category)}</span><strong>${c.count}</strong></div>
        <div class="progress-track"><div class="progress-fill" style="width:${((c.count / maxCat) * 100).toFixed(1)}%"></div></div>
      </div>
    `).join("");
  }

  const compList = document.getElementById("anCompletedList");
  const compTasks = compRes.ok ? compRes.data.tasks || [] : [];
  if (compTasks.length === 0) {
    compList.innerHTML = '<li class="empty-state">No completed tasks in this period yet.</li>';
  } else {
    compList.innerHTML = compTasks.map((t) => `
      <li class="compact-item">
        <span class="compact-title">${escapeHtml(t.title)}</span>
        <span class="badge badge-done">${escapeHtml((t.completed_at || "").slice(0, 10))}</span>
      </li>
    `).join("");
  }
}

// ---------------------------------------------------------------------------
// Bootstrap Event Wiring
// ---------------------------------------------------------------------------
document.addEventListener("DOMContentLoaded", () => {
  // Date header & defaults
  document.getElementById("pageDate").textContent = new Date().toLocaleDateString(undefined, {
    weekday: "long", year: "numeric", month: "long", day: "numeric",
  });
  document.getElementById("planDate").value = tomorrowISO();
  addSubjectRow("Python", "high");
  addSubjectRow("DBMS", "medium");

  // Sync theme label
  applyTheme(document.documentElement.getAttribute("data-theme"));
  document.getElementById("themeToggleBtn").addEventListener("click", toggleTheme);
  document.getElementById("settingsThemeBtn").addEventListener("click", toggleTheme);

  // Mobile sidebar
  document.getElementById("mobileMenuBtn").addEventListener("click", () => {
    document.getElementById("sidebar").classList.add("open");
    document.getElementById("sidebarBackdrop").classList.add("open");
  });
  document.getElementById("sidebarBackdrop").addEventListener("click", () => {
    document.getElementById("sidebar").classList.remove("open");
    document.getElementById("sidebarBackdrop").classList.remove("open");
  });

  // Navigation & jump buttons
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.jump));
  });

  // Chat controls
  document.getElementById("chatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    sendChatMessage(document.getElementById("messageInput").value);
  });
  const msgInput = document.getElementById("messageInput");
  msgInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendChatMessage(msgInput.value);
    }
  });
  msgInput.addEventListener("input", () => {
    msgInput.style.height = "auto";
    msgInput.style.height = `${Math.min(msgInput.scrollHeight, 120)}px`;
  });
  document.querySelectorAll(".suggestion-btn").forEach((b) => {
    b.addEventListener("click", () => sendChatMessage(b.dataset.prompt));
  });
  document.getElementById("newChatBtn").addEventListener("click", resetConversation);
  document.getElementById("settingsResetChatBtn").addEventListener("click", resetConversation);

  // Task form & filters
  document.getElementById("taskForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = document.getElementById("editTaskId").value;
    const payload = {
      title: document.getElementById("taskTitleInput").value.trim(),
      description: document.getElementById("taskDescInput").value.trim(),
      priority: document.getElementById("taskPriorityInput").value,
      category: document.getElementById("taskCategoryInput").value.trim() || "general",
      due_date: document.getElementById("taskDueInput").value || null,
    };
    const r = await apiFetch(editId ? `/api/tasks/${editId}` : "/api/tasks", {
      method: editId ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
    if (r.ok) {
      showToast(editId ? "Task updated!" : "Task added!");
      clearTaskForm();
      loadTasks();
    } else showToast(r.data.error || "Could not save task.", true);
  });
  document.getElementById("cancelEditBtn").addEventListener("click", clearTaskForm);

  ["filterStatus", "filterPriority", "filterCategory", "sortTasks", "filterOverdue"].forEach((id) => {
    document.getElementById(id).addEventListener("change", loadTasks);
  });
  document.getElementById("taskSearch").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadTasks, 220);
  });

  // Planner controls
  document.getElementById("addSubjectBtn").addEventListener("click", () => addSubjectRow("", "medium"));
  document.getElementById("plannerForm").addEventListener("submit", (e) => {
    e.preventDefault();
    submitPlan(false);
  });

  // Analytics period switch
  document.querySelectorAll(".pill-btn").forEach((b) => {
    b.addEventListener("click", () => loadAnalytics(b.dataset.period));
  });

  // Initial load: Overview only (minimal requests!)
  loadOverview();
});
