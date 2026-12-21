"use strict";

// ---- Element references (all looked up once, before any handler runs) ----
const messages = document.getElementById("messages");
const chatForm = document.getElementById("chatForm");
const chatInput = document.getElementById("chatInput");
const searchInput = document.getElementById("searchInput");
const categoryFilter = document.getElementById("categoryFilter");
const featureFilter = document.getElementById("featureFilter");
const placeGrid = document.getElementById("placeGrid");
const emptyState = document.getElementById("emptyState");
const resultStatus = document.getElementById("resultStatus");
const reportForm = document.getElementById("reportForm");
const reportFeedback = document.getElementById("reportFeedback");

// ---- Chatbot ----
const memoryPanel = document.getElementById("memoryPanel");
const resetChat = document.getElementById("resetChat");
const INTRO = "Hi! I'm AccessAble. How can I help you plan an informed visit?";

function bubble(text, who, data) {
  const d = document.createElement("div");
  d.className = "bubble " + who;
  d.textContent = text;
  if (data) {
    const bits = [];
    (data.tools_used || []).forEach((t) => bits.push("Tool: " + t.name));
    if ((data.sources || []).length) bits.push("Knowledge base: " + data.sources.map((s) => s.title).join("; "));
    if (data.used_memory) bits.push("Used what you told me earlier");
    if (bits.length) {
      const meta = document.createElement("div");
      meta.className = "meta";
      meta.textContent = bits.join(" \u2022 ");
      d.append(meta);
    }
    if ((data.trace || []).length) {
      const det = document.createElement("details");
      det.className = "trace";
      const sum = document.createElement("summary");
      sum.textContent = "How I answered";
      const ol = document.createElement("ol");
      data.trace.forEach((step) => { const li = document.createElement("li"); li.textContent = step; ol.append(li); });
      det.append(sum, ol);
      d.append(det);
    }
  }
  messages.appendChild(d);
  messages.scrollTop = messages.scrollHeight;
}

function showMemory(mem) {
  if (!mem) return;
  const bits = [];
  if ((mem.needs || []).length) bits.push("needs: " + mem.needs.join(", "));
  if (mem.category) bits.push("interested in " + mem.category.toLowerCase() + " places");
  if ((mem.topics || []).length) bits.push("last topic: " + mem.topics[mem.topics.length - 1]);
  memoryPanel.textContent = "What I remember: " + (bits.length ? bits.join(" \u2022 ") : "nothing yet.");
}

async function ask(message) {
  const text = message.trim();
  if (!text) return;
  bubble(text, "user");
  chatInput.value = "";
  const sendButton = chatForm.querySelector("button[type=submit]");
  sendButton.disabled = true;               // prevent double sends while waiting
  try {
    const r = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text })
    });
    const d = await r.json();
    bubble(d.reply || d.message || "Please try again.", "bot", d);
    showMemory(d.memory);
  } catch (e) {
    bubble("Assistant temporarily unavailable.", "bot");
  } finally {
    sendButton.disabled = false;
  }
}

chatForm.addEventListener("submit", (e) => {
  e.preventDefault();
  ask(chatInput.value);
});
document.querySelectorAll(".suggestions button").forEach((b) =>
  b.addEventListener("click", () => ask(b.textContent)));
resetChat.addEventListener("click", async () => {
  try { await fetch("/api/chat/reset", { method: "POST" }); } catch (e) { /* ignore */ }
  messages.replaceChildren();
  bubble(INTRO, "bot");
  showMemory({});
});

// ---- Directory search and filters ----
let latestPlacesRequest = 0;   // used to ignore responses that arrive out of order
let searchTimer;

function placeCard(p) {
  const card = document.createElement("article");
  card.className = "place";
  const pill = document.createElement("span");
  pill.className = "pill";
  pill.textContent = p.category;
  const h = document.createElement("h3");
  h.textContent = p.name;
  const a = document.createElement("p");
  a.textContent = p.address;
  const chips = document.createElement("div");
  chips.className = "chips";
  (p.features.length ? p.features : ["Features not yet verified"]).forEach((f) => {
    const s = document.createElement("span");
    s.textContent = f;
    chips.append(s);
  });
  const note = document.createElement("small");
  note.textContent = p.notes;
  card.append(pill, h, a, chips, note);
  return card;
}

async function loadPlaces() {
  const requestId = ++latestPlacesRequest;
  const q = new URLSearchParams({
    q: searchInput.value.trim(),
    category: categoryFilter.value,
    feature: featureFilter.value
  });
  try {
    const r = await fetch("/api/places?" + q);
    if (!r.ok) throw new Error("HTTP " + r.status);
    const data = await r.json();
    if (requestId !== latestPlacesRequest) return;   // a newer search has started
    placeGrid.replaceChildren(...data.map(placeCard));
    emptyState.textContent = "No matching listings found.";
    emptyState.classList.toggle("hidden", data.length > 0);
    resultStatus.textContent = data.length === 1 ? "1 place found." : data.length + " places found.";
  } catch (e) {
    if (requestId !== latestPlacesRequest) return;
    emptyState.textContent = "Unable to load directory.";
    emptyState.classList.remove("hidden");
    resultStatus.textContent = "Unable to load directory.";
  }
}

searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadPlaces, 250);          // wait until typing pauses
});
[categoryFilter, featureFilter].forEach((el) => el.addEventListener("change", loadPlaces));

// ---- Community report form ----
reportForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const button = form.querySelector("button");
  const data = Object.fromEntries(new FormData(form));
  button.disabled = true;                              // prevent duplicate submissions
  reportFeedback.className = "";
  reportFeedback.textContent = "Submitting...";
  try {
    const r = await fetch("/api/report", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data)
    });
    const d = await r.json();
    reportFeedback.textContent = d.message || (d.ok ? "Report submitted." : "Could not submit. Please try again.");
    reportFeedback.className = d.ok ? "success" : "error";
    if (d.ok) form.reset();
  } catch (err) {
    reportFeedback.textContent = "Could not submit. Please try again.";
    reportFeedback.className = "error";
  } finally {
    button.disabled = false;
  }
});
