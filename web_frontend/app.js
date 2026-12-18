const healthBadge = document.getElementById("health-badge");
const tokenInput = document.getElementById("token-input");
const convInput = document.getElementById("conversation-input");
const activeConvLabel = document.getElementById("active-conv-label");
const loadHistoryBtn = document.getElementById("load-history-btn");
const newChatBtn = document.getElementById("new-chat-btn");
const messagesEl = document.getElementById("messages");
const chatForm = document.getElementById("chat-form");
const messageInput = document.getElementById("message-input");
const sendBtn = document.getElementById("send-btn");

tokenInput.value = localStorage.getItem("nexus_bearer_token") || "";
tokenInput.addEventListener("input", () => {
  localStorage.setItem("nexus_bearer_token", tokenInput.value.trim());
});

function getConversationId() {
  const raw = convInput.value.trim() || "default";
  activeConvLabel.textContent = `Conversation: ${raw}`;
  return raw;
}

convInput.addEventListener("input", getConversationId);

function getHeaders() {
  const headers = { "Content-Type": "application/json" };
  const token = tokenInput.value.trim();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

function appendMessage(role, text) {
  const el = document.createElement("div");
  el.className = `message ${role}`;
  el.textContent = text;
  messagesEl.appendChild(el);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return el;
}

async function checkHealth() {
  try {
    const res = await fetch("/api/health");
    if (!res.ok) throw new Error("Health check failed");
    const data = await res.json();
    healthBadge.textContent = `Online (${data.model})`;
    healthBadge.className = "badge badge-ok";
  } catch {
    healthBadge.textContent = "Offline";
    healthBadge.className = "badge badge-err";
  }
}

async function loadHistory() {
  const convId = getConversationId();
  messagesEl.innerHTML = "";
  try {
    const res = await fetch(`/api/conversations/${encodeURIComponent(convId)}/messages`, {
      headers: getHeaders(),
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    const data = await res.json();
    for (const msg of data.messages || []) {
      appendMessage(msg.role, msg.content);
    }
  } catch (err) {
    appendMessage("error", `Failed to load history: ${err.message}`);
  }
}

async function sendMessage(text) {
  const convId = getConversationId();
  appendMessage("user", text);
  const assistantEl = appendMessage("assistant", "");
  sendBtn.disabled = true;

  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({ conversation_id: convId, message: text }),
    });
    if (!res.ok || !res.body) {
      throw new Error(`HTTP ${res.status}`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";

      for (const part of parts) {
        const line = part.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        const payload = JSON.parse(line.slice(6));
        if (payload.type === "chunk") {
          assistantEl.textContent += payload.text;
          messagesEl.scrollTop = messagesEl.scrollHeight;
        } else if (payload.type === "done" && !assistantEl.textContent) {
          assistantEl.textContent = payload.text || "";
        } else if (payload.type === "error") {
          appendMessage("error", payload.detail || "Stream error");
        }
      }
    }
  } catch (err) {
    assistantEl.remove();
    appendMessage("error", `Error: ${err.message}`);
  } finally {
    sendBtn.disabled = false;
  }
}

chatForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = messageInput.value.trim();
  if (!text) return;
  messageInput.value = "";
  sendMessage(text);
});

messageInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    chatForm.requestSubmit();
  }
});

loadHistoryBtn.addEventListener("click", loadHistory);
newChatBtn.addEventListener("click", () => {
  convInput.value = `chat-${Date.now()}`;
  getConversationId();
  messagesEl.innerHTML = "";
});

checkHealth();
