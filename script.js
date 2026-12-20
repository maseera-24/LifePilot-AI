/* LifePilot AI — 100% Static Gemini Chatbot */
(function () {
  "use strict";

  const GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models";
  const DEFAULT_MODEL = "gemini-3.8-flash";
  const MAX_CONTEXT_MESSAGES = 16;
  const MAX_SAVED_CHATS = 40;

  const STORAGE_KEYS = {
    CHATS: "lifepilot_conversations",
    ACTIVE_ID: "lifepilot_active_chat_id",
    THEME: "lifepilot_theme",
    MODEL: "lifepilot_model",
  };

  const SYSTEM_INSTRUCTION =
    "You are LifePilot AI, a helpful, accurate, and conversational general-purpose AI assistant. " +
    "Help with general questions, coding, debugging, writing, learning, and brainstorming. " +
    "Format responses clearly using Markdown headings, lists, tables, and fenced code blocks when helpful.";

  // API key lives ONLY in JavaScript memory for this tab.
  let memoryApiKey = "";
  let activeModel = DEFAULT_MODEL;
  let conversations = [];
  let activeChatId = null;
  let isStreaming = false;
  let activeController = null;

  // DOM Elements
  const appShell = document.getElementById("appShell");
  const sidebarBackdrop = document.getElementById("sidebarBackdrop");
  const collapseSidebarBtn = document.getElementById("collapseSidebarBtn");
  const expandSidebarBtn = document.getElementById("expandSidebarBtn");
  const newChatBtn = document.getElementById("newChatBtn");
  const headerNewChatBtn = document.getElementById("headerNewChatBtn");
  const historyList = document.getElementById("historyList");
  const clearAllBtn = document.getElementById("clearAllBtn");
  const openSettingsBtn = document.getElementById("openSettingsBtn");
  const apiStatusBtn = document.getElementById("apiStatusBtn");
  const apiStatusText = document.getElementById("apiStatusText");
  const modelBadge = document.getElementById("modelBadge");

  const sidebarThemeBtn = document.getElementById("sidebarThemeBtn");
  const sidebarThemeLabel = document.getElementById("sidebarThemeLabel");
  const headerThemeBtn = document.getElementById("headerThemeBtn");
  const modalThemeBtn = document.getElementById("modalThemeBtn");

  const chatViewport = document.getElementById("chatViewport");
  const welcomeScreen = document.getElementById("welcomeScreen");
  const chatMessages = document.getElementById("chatMessages");
  const chatForm = document.getElementById("chatForm");
  const messageInput = document.getElementById("messageInput");
  const sendBtn = document.getElementById("sendBtn");
  const stopBtn = document.getElementById("stopBtn");
  const toastEl = document.getElementById("toast");

  // Settings Modal
  const settingsModal = document.getElementById("settingsModal");
  const closeSettingsBtn = document.getElementById("closeSettingsBtn");
  const apiKeyInput = document.getElementById("apiKeyInput");
  const toggleKeyVisBtn = document.getElementById("toggleKeyVisBtn");
  const saveKeyBtn = document.getElementById("saveKeyBtn");
  const testKeyBtn = document.getElementById("testKeyBtn");
  const clearKeyBtn = document.getElementById("clearKeyBtn");
  const keyStatusMsg = document.getElementById("keyStatusMsg");
  const modelSelect = document.getElementById("modelSelect");
  const modalClearHistoryBtn = document.getElementById("modalClearHistoryBtn");

  // ---------------------------------------------------------------------------
  // Safe Storage Helpers
  // ---------------------------------------------------------------------------
  function safeGet(key, fallback = null) {
    try {
      const val = localStorage.getItem(key);
      return val !== null ? val : fallback;
    } catch (e) {
      return fallback;
    }
  }

  function safeSet(key, value) {
    try {
      localStorage.setItem(key, value);
      return true;
    } catch (e) {
      return false;
    }
  }

  function saveConversations() {
    const trimmed = conversations.slice(0, MAX_SAVED_CHATS);
    if (!safeSet(STORAGE_KEYS.CHATS, JSON.stringify(trimmed))) {
      showToast("Storage full: older chats may not persist.");
    }
    if (activeChatId) {
      safeSet(STORAGE_KEYS.ACTIVE_ID, activeChatId);
    }
  }

  function loadConversations() {
    try {
      const raw = safeGet(STORAGE_KEYS.CHATS, "[]");
      const parsed = JSON.parse(raw);
      conversations = Array.isArray(parsed) ? parsed : [];
    } catch (e) {
      conversations = [];
    }
    const savedId = safeGet(STORAGE_KEYS.ACTIVE_ID, null);
    if (savedId && conversations.some((c) => c.id === savedId)) {
      activeChatId = savedId;
    } else if (conversations.length > 0) {
      activeChatId = conversations[0].id;
    } else {
      activeChatId = null;
    }
  }

  // ---------------------------------------------------------------------------
  // UI Helpers
  // ---------------------------------------------------------------------------
  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => toastEl.classList.remove("show"), 2600);
  }

  function scrollToBottom() {
    chatViewport.scrollTop = chatViewport.scrollHeight;
  }

  function updateApiStatusUI() {
    const connected = Boolean(memoryApiKey);
    apiStatusBtn.classList.toggle("disconnected", !connected);
    apiStatusText.textContent = connected ? "Connected" : "No API Key";
    modelBadge.textContent = activeModel;
  }

  function applyTheme(theme) {
    const next = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    safeSet(STORAGE_KEYS.THEME, next);
    if (sidebarThemeLabel) {
      sidebarThemeLabel.textContent = next === "dark" ? "Light mode" : "Dark mode";
    }
  }

  function toggleTheme() {
    const current = document.documentElement.getAttribute("data-theme") || "dark";
    applyTheme(current === "dark" ? "light" : "dark");
  }

  function isMobile() {
    return window.matchMedia("(max-width: 768px)").matches;
  }

  function closeMobileSidebar() {
    appShell.classList.remove("mobile-sidebar-open");
  }

  // ---------------------------------------------------------------------------
  // Safe Markdown Renderer
  // ---------------------------------------------------------------------------
  function escapeHtml(str) {
    return str
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function sanitizeUrl(url) {
    const trimmed = (url || "").trim();
    if (/^https?:\/\//i.test(trimmed)) {
      return escapeHtml(trimmed);
    }
    return "#";
  }

  function renderInline(text) {
    let out = escapeHtml(text);
    out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, url) => {
      const safe = sanitizeUrl(url);
      return `<a href="${safe}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });
    return out;
  }

  function renderMarkdown(raw) {
    if (!raw) return "";
    const codeBlocks = [];
    const text = raw.replace(/```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = codeBlocks.length;
      const safeLang = escapeHtml(lang || "code");
      const safeCode = escapeHtml(code.replace(/\n$/, ""));
      codeBlocks.push(
        `<div class="code-block">` +
          `<div class="code-block-header"><span>${safeLang}</span>` +
          `<button type="button" class="code-copy-btn">Copy</button></div>` +
          `<pre><code>${safeCode}</code></pre></div>`
      );
      return `@@CODE_${idx}@@`;
    });

    const lines = text.split("\n");
    const parts = [];
    let inUl = false;
    let inOl = false;
    let tableRows = [];

    function flushLists() {
      if (inUl) { parts.push("</ul>"); inUl = false; }
      if (inOl) { parts.push("</ol>"); inOl = false; }
    }

    function flushTable() {
      if (!tableRows.length) return;
      const rows = tableRows.filter((r) => !/^\|?[\s:-]+\|[\s|:-]*$/.test(r.trim()));
      if (rows.length) {
        parts.push('<div style="overflow-x:auto"><table>');
        rows.forEach((row, i) => {
          const cells = row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
          const tag = i === 0 ? "th" : "td";
          parts.push(`<tr>${cells.map((c) => `<${tag}>${renderInline(c)}</${tag}>`).join("")}</tr>`);
        });
        parts.push("</table></div>");
      }
      tableRows = [];
    }

    for (const line of lines) {
      const t = line.trim();
      if (/^@@CODE_\d+@@$/.test(t)) {
        flushLists();
        flushTable();
        parts.push(codeBlocks[Number(t.replace(/\D/g, ""))] || "");
        continue;
      }
      if (t.startsWith("|") && t.includes("|")) {
        flushLists();
        tableRows.push(t);
        continue;
      } else {
        flushTable();
      }
      if (!t) {
        flushLists();
        continue;
      }
      const h = t.match(/^(#{1,3})\s+(.+)$/);
      if (h) {
        flushLists();
        parts.push(`<h${h[1].length}>${renderInline(h[2])}</h${h[1].length}>`);
        continue;
      }
      const ul = t.match(/^[-*]\s+(.+)$/);
      if (ul) {
        if (inOl) { parts.push("</ol>"); inOl = false; }
        if (!inUl) { parts.push("<ul>"); inUl = true; }
        parts.push(`<li>${renderInline(ul[1])}</li>`);
        continue;
      }
      const ol = t.match(/^\d+\.\s+(.+)$/);
      if (ol) {
        if (inUl) { parts.push("</ul>"); inUl = false; }
        if (!inOl) { parts.push("<ol>"); inOl = true; }
        parts.push(`<li>${renderInline(ol[1])}</li>`);
        continue;
      }
      flushLists();
      parts.push(`<p>${renderInline(t)}</p>`);
    }
    flushLists();
    flushTable();
    return parts.join("");
  }

  function bindCodeCopyButtons(container) {
    container.querySelectorAll(".code-copy-btn").forEach((btn) => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = "1";
      btn.addEventListener("click", () => {
        const code = btn.closest(".code-block")?.querySelector("pre")?.textContent || "";
        navigator.clipboard.writeText(code).then(() => {
          btn.textContent = "Copied!";
          setTimeout(() => { btn.textContent = "Copy"; }, 1400);
        });
      });
    });
  }

  // ---------------------------------------------------------------------------
  // Conversation & Rendering
  // ---------------------------------------------------------------------------
  function getActiveChat() {
    return conversations.find((c) => c.id === activeChatId) || null;
  }

  function createNewChat() {
    if (isStreaming && activeController) activeController.abort();
    activeChatId = null;
    renderHistory();
    renderActiveChat();
    closeMobileSidebar();
    messageInput.focus();
  }

  function ensureActiveChat(firstPrompt) {
    let chat = getActiveChat();
    if (!chat) {
      const title = firstPrompt.trim().slice(0, 42) + (firstPrompt.length > 42 ? "..." : "");
      chat = {
        id: "chat_" + Date.now() + "_" + Math.random().toString(36).slice(2, 6),
        title: title || "New Chat",
        messages: [],
        updatedAt: Date.now(),
      };
      conversations.unshift(chat);
      activeChatId = chat.id;
      saveConversations();
      renderHistory();
    }
    return chat;
  }

  function deleteChat(chatId) {
    conversations = conversations.filter((c) => c.id !== chatId);
    if (activeChatId === chatId) {
      activeChatId = conversations.length ? conversations[0].id : null;
    }
    saveConversations();
    renderHistory();
    renderActiveChat();
  }

  function renderHistory() {
    historyList.innerHTML = "";
    if (!conversations.length) {
      const empty = document.createElement("li");
      empty.className = "help-text";
      empty.style.padding = "8px 10px";
      empty.textContent = "No conversations yet.";
      historyList.appendChild(empty);
      return;
    }

    conversations.forEach((chat) => {
      const li = document.createElement("li");
      li.className = "history-item" + (chat.id === activeChatId ? " active" : "");

      const titleSpan = document.createElement("span");
      titleSpan.className = "history-title";
      titleSpan.textContent = chat.title;
      titleSpan.addEventListener("click", () => {
        if (isStreaming) return;
        activeChatId = chat.id;
        saveConversations();
        renderHistory();
        renderActiveChat();
        closeMobileSidebar();
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "history-del-btn";
      delBtn.title = "Delete conversation";
      delBtn.textContent = "×";
      delBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteChat(chat.id);
      });

      li.appendChild(titleSpan);
      li.appendChild(delBtn);
      historyList.appendChild(li);
    });
  }

  function appendMessageNode(msg, isLastModel) {
    const row = document.createElement("div");
    row.className = "msg-row " + (msg.role === "user" ? "user" : "model");

    if (msg.role !== "user") {
      const avatar = document.createElement("div");
      avatar.className = "msg-avatar";
      avatar.textContent = "AI";
      row.appendChild(avatar);
    }

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";

    const content = document.createElement("div");
    content.className = "msg-content";
    if (msg.role === "user") {
      content.textContent = msg.text;
    } else {
      content.innerHTML = renderMarkdown(msg.text);
      bindCodeCopyButtons(content);
    }
    bubble.appendChild(content);

    if (msg.role !== "user") {
      const meta = document.createElement("div");
      meta.className = "msg-meta";

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "msg-action-btn";
      copyBtn.textContent = "Copy";
      copyBtn.addEventListener("click", () => {
        navigator.clipboard.writeText(msg.text || "").then(() => showToast("Copied to clipboard"));
      });
      meta.appendChild(copyBtn);

      if (isLastModel) {
        const regenBtn = document.createElement("button");
        regenBtn.type = "button";
        regenBtn.className = "msg-action-btn";
        regenBtn.textContent = "Regenerate";
        regenBtn.addEventListener("click", () => regenerateLastResponse());
        meta.appendChild(regenBtn);
      }

      bubble.appendChild(meta);
    }

    row.appendChild(bubble);
    chatMessages.appendChild(row);
    return { row, content, bubble };
  }

  function renderActiveChat() {
    const chat = getActiveChat();
    if (!chat || !chat.messages.length) {
      welcomeScreen.classList.remove("hidden");
      chatMessages.classList.add("hidden");
      chatMessages.innerHTML = "";
      return;
    }
    welcomeScreen.classList.add("hidden");
    chatMessages.classList.remove("hidden");
    chatMessages.innerHTML = "";

    chat.messages.forEach((m, idx) => {
      const isLastModel = m.role === "model" && idx === chat.messages.length - 1;
      appendMessageNode(m, isLastModel);
    });
    scrollToBottom();
  }

  // ---------------------------------------------------------------------------
  // Gemini REST API Integration (Direct Browser Fetch + SSE Streaming)
  // ---------------------------------------------------------------------------
  function friendlyApiError(status, apiMsg) {
    const lower = (apiMsg || "").toLowerCase();
    if (status === 401 || status === 403 || lower.includes("api key")) {
      return "Invalid or unauthorized Gemini API key. Please check your key in Settings.";
    }
    if (status === 404 || lower.includes("not found")) {
      return `The model "${activeModel}" was not found or is unsupported. Try switching models in Settings.`;
    }
    if (status === 429 || lower.includes("quota") || lower.includes("rate")) {
      return "Gemini API quota or rate limit exceeded. Please wait a moment and try again.";
    }
    if (status >= 500) {
      return "Gemini service is temporarily unavailable. Please try again shortly.";
    }
    return "Gemini request failed. Please check your connection and try again.";
  }

  function buildContents(messages) {
    return messages.slice(-MAX_CONTEXT_MESSAGES).map((m) => ({
      role: m.role === "user" ? "user" : "model",
      parts: [{ text: m.text }],
    }));
  }

  function isDevMode() {
    return (
      location.hostname === "localhost" ||
      location.hostname === "127.0.0.1" ||
      location.protocol === "file:"
    );
  }

  function extractTextFromPayload(data) {
    if (!data || !Array.isArray(data.candidates)) return "";
    let out = "";
    for (const candidate of data.candidates) {
      const parts = candidate?.content?.parts;
      if (!Array.isArray(parts)) continue;
      for (const part of parts) {
        if (typeof part?.text === "string" && !part?.thought) {
          out += part.text;
        }
      }
    }
    return out;
  }

  function diagnoseBlockOrEmpty(lastPayload) {
    const blockReason = lastPayload?.promptFeedback?.blockReason;
    if (blockReason) {
      return `Request was blocked by Gemini safety filters (${blockReason}).`;
    }
    const finishReason = lastPayload?.candidates?.[0]?.finishReason;
    if (finishReason && finishReason !== "STOP" && finishReason !== "MAX_TOKENS") {
      return `Response stopped early (${finishReason}).`;
    }
    return null;
  }

  async function fetchNonStreamingFallback(requestBody, signal) {
    const url = `${GEMINI_API_BASE}/${encodeURIComponent(activeModel)}:generateContent`;
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-goog-api-key": memoryApiKey,
      },
      body: JSON.stringify(requestBody),
      signal,
    });
    if (!res.ok) {
      const errJson = await res.json().catch(() => ({}));
      throw new Error(friendlyApiError(res.status, errJson?.error?.message));
    }
    const data = await res.json();
    const text = extractTextFromPayload(data);
    const blockMsg = diagnoseBlockOrEmpty(data);
    if (!text.trim() && blockMsg) {
      throw new Error(blockMsg);
    }
    return text;
  }

  async function sendMessage(rawText) {
    const text = (rawText || "").trim();
    if (!text || isStreaming) return;

    if (!memoryApiKey) {
      showToast("Please connect your Gemini API key in Settings.");
      openSettings();
      return;
    }

    const chat = ensureActiveChat(text);
    chat.messages.push({ role: "user", text, ts: Date.now() });
    chat.updatedAt = Date.now();
    saveConversations();

    messageInput.value = "";
    messageInput.style.height = "auto";
    sendBtn.disabled = true;

    renderActiveChat();

    const modelMsg = { role: "model", text: "", ts: Date.now() };
    const { content } = appendMessageNode(modelMsg, false);
    content.innerHTML = '<span class="typing-dots"><span></span><span></span><span></span></span>';
    scrollToBottom();

    isStreaming = true;
    stopBtn.classList.remove("hidden");
    activeController = new AbortController();

    const requestBody = {
      system_instruction: { parts: [{ text: SYSTEM_INSTRUCTION }] },
      contents: buildContents(chat.messages),
    };

    try {
      const url = `${GEMINI_API_BASE}/${encodeURIComponent(activeModel)}:streamGenerateContent?alt=sse`;
      const res = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-goog-api-key": memoryApiKey,
        },
        body: JSON.stringify(requestBody),
        signal: activeController.signal,
      });

      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(friendlyApiError(res.status, errJson?.error?.message));
      }

      const contentType = res.headers.get("content-type") || "";
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let sseEventCount = 0;
      let lastPayload = null;
      let lastFinishReason = "";

      function processSseEvent(rawEvent) {
        const lines = rawEvent.split(/\r?\n/);
        const dataLines = [];
        for (const line of lines) {
          if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trimStart());
          }
        }
        if (!dataLines.length) return;
        const jsonStr = dataLines.join("\n").trim();
        if (!jsonStr || jsonStr === "[DONE]") return;

        sseEventCount += 1;
        try {
          const data = JSON.parse(jsonStr);
          lastPayload = data;
          const finish = data?.candidates?.[0]?.finishReason;
          if (finish) lastFinishReason = finish;

          const chunkText = extractTextFromPayload(data);
          if (chunkText) {
            modelMsg.text += chunkText;
            content.innerHTML = renderMarkdown(modelMsg.text);
            bindCodeCopyButtons(content);
            scrollToBottom();
          }
        } catch (e) {
          if (isDevMode()) {
            console.warn("[LifePilot] Failed to parse SSE JSON frame:", e.message);
          }
        }
      }

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split(/\r?\n\r?\n/);
        buffer = events.pop() || "";
        for (const evt of events) {
          processSseEvent(evt);
        }
      }

      buffer += decoder.decode();
      if (buffer.trim()) {
        processSseEvent(buffer);
      }

      if (isDevMode()) {
        console.info("[LifePilot Diagnostics]", {
          status: res.status,
          model: activeModel,
          contentType,
          sseEventCount,
          extractedChars: modelMsg.text.length,
          finishReason: lastFinishReason || "none",
        });
      }

      if (!modelMsg.text.trim()) {
        const blockMsg = diagnoseBlockOrEmpty(lastPayload);
        if (blockMsg) {
          throw new Error(blockMsg);
        }
        // One controlled non-streaming fallback when HTTP 200 stream yielded no text
        const fallbackText = await fetchNonStreamingFallback(requestBody, activeController.signal);
        if (fallbackText.trim()) {
          modelMsg.text = fallbackText;
        } else {
          throw new Error("Gemini returned an empty response. Please try again.");
        }
      }

      chat.messages.push(modelMsg);
      saveConversations();
      renderActiveChat();
    } catch (err) {
      if (err.name === "AbortError") {
        if (modelMsg.text.trim()) {
          chat.messages.push(modelMsg);
          saveConversations();
          renderActiveChat();
        } else {
          content.innerHTML = "<p><em>Generation stopped.</em></p>";
        }
      } else {
        const msg = err.message && !err.message.includes("AIza")
          ? err.message
          : "Network error. Please check your internet connection.";
        content.innerHTML = `<p style="color:var(--danger)"><strong>Error:</strong> ${escapeHtml(msg)}</p>`;
      }
    } finally {
      isStreaming = false;
      activeController = null;
      stopBtn.classList.add("hidden");
      sendBtn.disabled = !messageInput.value.trim();
      scrollToBottom();
    }
  }

  function regenerateLastResponse() {
    if (isStreaming) return;
    const chat = getActiveChat();
    if (!chat || chat.messages.length < 2) return;
    if (chat.messages[chat.messages.length - 1].role === "model") {
      chat.messages.pop();
    }
    const lastUser = chat.messages[chat.messages.length - 1];
    if (!lastUser || lastUser.role !== "user") return;
    const prompt = lastUser.text;
    chat.messages.pop();
    saveConversations();
    sendMessage(prompt);
  }

  // ---------------------------------------------------------------------------
  // Settings Modal & BYOK Management
  // ---------------------------------------------------------------------------
  function openSettings() {
    apiKeyInput.value = memoryApiKey ? "••••••••••••••••••••" : "";
    apiKeyInput.type = "password";
    toggleKeyVisBtn.textContent = "Show";
    keyStatusMsg.textContent = memoryApiKey
      ? "API key is connected in memory for this session."
      : "No API key connected.";
    modelSelect.value = activeModel;
    settingsModal.classList.remove("hidden");
  }

  function closeSettings() {
    settingsModal.classList.add("hidden");
    apiKeyInput.value = "";
  }

  saveKeyBtn.addEventListener("click", () => {
    const val = apiKeyInput.value.trim();
    if (!val || val.startsWith("••")) {
      showToast("Enter a valid Gemini API key.");
      return;
    }
    memoryApiKey = val;
    apiKeyInput.value = "••••••••••••••••••••";
    keyStatusMsg.textContent = "API key connected in memory.";
    updateApiStatusUI();
    showToast("Gemini API key connected");
  });

  clearKeyBtn.addEventListener("click", () => {
    memoryApiKey = "";
    apiKeyInput.value = "";
    keyStatusMsg.textContent = "API key disconnected.";
    updateApiStatusUI();
    showToast("API key disconnected");
  });

  toggleKeyVisBtn.addEventListener("click", () => {
    if (apiKeyInput.type === "password") {
      apiKeyInput.type = "text";
      toggleKeyVisBtn.textContent = "Hide";
    } else {
      apiKeyInput.type = "password";
      toggleKeyVisBtn.textContent = "Show";
    }
  });

  testKeyBtn.addEventListener("click", async () => {
    const candidate = apiKeyInput.value.trim();
    const keyToTest = candidate && !candidate.startsWith("••") ? candidate : memoryApiKey;
    if (!keyToTest) {
      keyStatusMsg.textContent = "Please enter an API key first.";
      return;
    }
    keyStatusMsg.textContent = "Testing connection...";
    try {
      const url = `${GEMINI_API_BASE}/${encodeURIComponent(activeModel)}:generateContent`;
      const res = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-goog-api-key": keyToTest,
        },
        body: JSON.stringify({
          contents: [{ role: "user", parts: [{ text: "Hi" }] }],
          generationConfig: { maxOutputTokens: 5 },
        }),
      });
      if (res.ok) {
        memoryApiKey = keyToTest;
        apiKeyInput.value = "••••••••••••••••••••";
        updateApiStatusUI();
        keyStatusMsg.textContent = "Connection successful! API key is active.";
      } else {
        const err = await res.json().catch(() => ({}));
        keyStatusMsg.textContent = friendlyApiError(res.status, err?.error?.message);
      }
    } catch (e) {
      keyStatusMsg.textContent = "Network error while testing connection.";
    }
  });

  modelSelect.addEventListener("change", () => {
    activeModel = modelSelect.value || DEFAULT_MODEL;
    safeSet(STORAGE_KEYS.MODEL, activeModel);
    updateApiStatusUI();
    showToast(`Model set to ${activeModel}`);
  });

  // ---------------------------------------------------------------------------
  // Event Listeners
  // ---------------------------------------------------------------------------
  collapseSidebarBtn.addEventListener("click", () => {
    if (isMobile()) closeMobileSidebar();
    else appShell.classList.add("sidebar-collapsed");
  });

  expandSidebarBtn.addEventListener("click", () => {
    if (isMobile()) appShell.classList.toggle("mobile-sidebar-open");
    else appShell.classList.toggle("sidebar-collapsed");
  });

  sidebarBackdrop.addEventListener("click", closeMobileSidebar);
  newChatBtn.addEventListener("click", createNewChat);
  headerNewChatBtn.addEventListener("click", createNewChat);

  function handleClearAll() {
    if (!conversations.length) return;
    if (window.confirm("Clear all saved conversations from this browser?")) {
      conversations = [];
      activeChatId = null;
      saveConversations();
      renderHistory();
      renderActiveChat();
      showToast("All conversations cleared");
    }
  }

  clearAllBtn.addEventListener("click", handleClearAll);
  modalClearHistoryBtn.addEventListener("click", handleClearAll);

  openSettingsBtn.addEventListener("click", openSettings);
  apiStatusBtn.addEventListener("click", openSettings);
  closeSettingsBtn.addEventListener("click", closeSettings);
  settingsModal.addEventListener("click", (e) => {
    if (e.target === settingsModal) closeSettings();
  });

  sidebarThemeBtn.addEventListener("click", toggleTheme);
  headerThemeBtn.addEventListener("click", toggleTheme);
  modalThemeBtn.addEventListener("click", toggleTheme);

  chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    sendMessage(messageInput.value);
  });

  messageInput.addEventListener("input", () => {
    sendBtn.disabled = !messageInput.value.trim() || isStreaming;
    messageInput.style.height = "auto";
    messageInput.style.height = Math.min(messageInput.scrollHeight, 180) + "px";
  });

  messageInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!sendBtn.disabled) sendMessage(messageInput.value);
    }
  });

  stopBtn.addEventListener("click", () => {
    if (activeController) activeController.abort();
  });

  document.querySelectorAll(".suggestion-card").forEach((card) => {
    card.addEventListener("click", () => {
      const prompt = card.getAttribute("data-prompt") || "";
      sendMessage(prompt);
    });
  });

  // ---------------------------------------------------------------------------
  // Initialize
  // ---------------------------------------------------------------------------
  const storedModel = safeGet(STORAGE_KEYS.MODEL, DEFAULT_MODEL);
  activeModel = storedModel && storedModel !== "gemini-2.5-flash" ? storedModel : DEFAULT_MODEL;
  applyTheme(safeGet(STORAGE_KEYS.THEME, "dark"));
  loadConversations();
  updateApiStatusUI();
  renderHistory();
  renderActiveChat();
})();
