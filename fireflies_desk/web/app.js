"use strict";

const $ = (sel) => document.querySelector(sel);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

let state = null;
let busy = false;
let settingsOpen = false;
let lastSignature = "";

/* ------------------------------------------------------------------ api */

async function call(path, payload) {
  const options = { method: payload === undefined ? "GET" : "POST" };
  if (payload !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(payload);
  }
  const response = await fetch(path, options);
  let data = {};
  try { data = await response.json(); } catch (_) { /* empty body */ }
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function toast(message, kind, detail) {
  const node = el("div", "toast" + (kind ? " " + kind : ""));
  node.append(el("div", null, message));
  if (detail) node.append(el("div", "t-detail", detail));
  $("#toasts").append(node);
  setTimeout(() => {
    node.style.transition = "opacity .3s";
    node.style.opacity = "0";
    setTimeout(() => node.remove(), 320);
  }, kind === "bad" ? 8000 : 4500);
}

/* -------------------------------------------------------------- rendering */

function relative(iso) {
  if (!iso) return "never";
  const seconds = Math.round((Date.now() - Date.parse(iso)) / 1000);
  if (!Number.isFinite(seconds)) return "never";
  if (seconds < 90) return "just now";
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86400)} d ago`;
}

function renderStatus() {
  const pill = $("#status-pill");
  const status = state.status;
  pill.classList.toggle("bad", status.last_poll_ok === false);
  if (!status.key_configured) {
    pill.textContent = "no API key";
  } else if (status.last_poll_ok === false) {
    pill.textContent = "check failed";
    pill.title = status.last_error || "";
  } else {
    const unseen = status.unseen;
    pill.textContent = (unseen ? `${unseen} new · ` : "") + `checked ${relative(status.last_poll)}`;
    pill.title = status.last_error || "";
  }
  $("#subtitle").textContent = state.meetings.length
    ? `${state.meetings.length} meetings · saving to ${status.transcript_dir}`
    : "meeting inbox";
  $("#mark-all").hidden = !status.unseen;
  $("#key-file").textContent = status.key_file;
}

function fileLine(kind, info) {
  const row = el("div");
  row.append(el("span", null, `${kind}: `));
  const link = el("a", null, info.path);
  link.title = "Open the containing folder";
  link.onclick = () => call("/api/reveal", { path: info.path }).catch(() => {});
  row.append(link);
  if (!info.exists) row.append(el("span", null, "  (moved or deleted)"));
  return row;
}

function meetingNode(meeting) {
  const node = el("div", "meeting" + (meeting.seen ? "" : " unseen"));
  node.id = "m-" + meeting.id;
  const main = el("div", "m-main");
  main.append(el("div", "m-title", meeting.title));

  const bits = [meeting.when, meeting.duration];
  const people = (meeting.attendees || []).map((a) => a.replace(/\s*<[^>]*>$/, ""));
  if (people.length) {
    bits.push(people.length > 4 ? `${people.length} attendees` : people.join(", "));
  }
  main.append(el("div", "m-meta", bits.filter(Boolean).join("  ·  ")));

  const badges = el("div", "m-badges");
  if (!meeting.seen) badges.append(el("span", "badge new", "new"));
  if (!meeting.summary_ready) badges.append(el("span", "badge pending", "summary processing"));
  if (meeting.silent) badges.append(el("span", "badge", "silent"));
  const saved = Object.entries(meeting.downloads || {}).filter(([, i]) => i.exists);
  for (const [kind] of saved) badges.append(el("span", "badge saved", "✓ " + kind));
  if (badges.children.length) main.append(badges);
  node.append(main);

  const actions = el("div", "m-actions");
  const both = el("button", "btn tiny primary", "Download both");
  both.onclick = () => download(meeting.id, ["transcript", "summary"], both);
  actions.append(both);

  const transcript = el("button", "btn tiny", "Transcript");
  transcript.onclick = () => download(meeting.id, ["transcript"], transcript);
  actions.append(transcript);

  const summary = el("button", "btn tiny", "Summary");
  summary.onclick = () => download(meeting.id, ["summary"], summary);
  actions.append(summary);

  if (meeting.url) {
    const open = el("a", "btn tiny ghost", "Fireflies ↗");
    open.href = meeting.url;
    open.target = "_blank";
    open.rel = "noreferrer";
    actions.append(open);
  }
  if (!meeting.seen) {
    const seen = el("button", "btn tiny ghost", "Dismiss");
    seen.onclick = async () => {
      seen.disabled = true;
      await call("/api/seen", { id: meeting.id }).then(apply).catch((e) => toast(e.message, "bad"));
    };
    actions.append(seen);
  }
  node.append(actions);

  if (saved.length) {
    const files = el("div", "m-files");
    for (const [kind, info] of saved) files.append(fileLine(kind, info));
    node.append(files);
  }
  return node;
}

function renderMeetings() {
  const wrap = $("#meetings");
  const signature = JSON.stringify(state.meetings.map((m) => [
    m.id, m.seen, m.summary_ready, Object.keys(m.downloads || {}).join(","),
  ]));
  if (signature === lastSignature) return;
  lastSignature = signature;

  wrap.replaceChildren(...state.meetings.map(meetingNode));
  $("#empty").hidden = state.meetings.length > 0;
  $("#empty-days").textContent = state.config.lookback_days;
}

function renderSettings() {
  for (const input of document.querySelectorAll("[data-config]")) {
    const key = input.dataset.config;
    if (!(key in state.config)) continue;
    if (input.type === "checkbox") input.checked = !!state.config[key];
    else if (document.activeElement !== input) input.value = state.config[key];
  }
  const presets = $("#presets");
  presets.replaceChildren(...state.presets.map((preset) => {
    const button = el("button", "btn tiny ghost", preset.label);
    button.onclick = () => {
      $("#download_dir").value = preset.path;
      saveConfig({ download_dir: preset.path });
    };
    return button;
  }));
}

function apply(data) {
  state = data.state || data;
  const ready = state.status.key_configured;
  // Before there is a key, Check now and Settings have nothing to act on.
  $("#setup").hidden = ready;
  $("#list-wrap").hidden = !ready;
  $("#refresh").hidden = !ready;
  $("#settings-toggle").hidden = !ready;
  $("#settings").hidden = !settingsOpen || !ready;
  renderStatus();
  renderSettings();
  renderMeetings();
}

/* ---------------------------------------------------------------- actions */

async function download(id, kinds, button) {
  if (busy) return;
  busy = true;
  const label = button.textContent;
  button.textContent = "Saving…";
  button.disabled = true;
  try {
    const result = await call("/api/download", { id, kinds });
    const names = (result.written || []).map((p) => p.split("/").pop());
    toast(`Saved ${kinds.join(" + ")}`, "good", names.join("\n"));
    apply(result);
  } catch (error) {
    toast("Download failed", "bad", error.message);
  } finally {
    button.textContent = label;
    button.disabled = false;
    busy = false;
  }
}

async function refresh(manual) {
  const button = $("#refresh");
  if (manual) {
    button.disabled = true;
    button.textContent = "Checking…";
    $("#status-pill").classList.add("busy");
  }
  try {
    const result = manual ? await call("/api/refresh", {}) : await call("/api/state");
    apply(result);
    if (manual) {
      toast(result.new ? `${result.new} new recording${result.new > 1 ? "s" : ""}`
                       : "No new recordings", result.new ? "good" : undefined,
            `${result.listed} meetings in the last ${state.config.lookback_days} days`);
    }
  } catch (error) {
    if (manual) toast("Check failed", "bad", error.message);
  } finally {
    if (manual) {
      button.disabled = false;
      button.textContent = "Check now";
      $("#status-pill").classList.remove("busy");
    }
  }
}

let saveTimer = null;
async function saveConfig(patch) {
  clearTimeout(saveTimer);
  try {
    apply(await call("/api/config", { config: patch }));
    $("#settings-saved").textContent = "Saved";
    saveTimer = setTimeout(() => ($("#settings-saved").textContent = ""), 1600);
  } catch (error) {
    toast("Could not save settings", "bad", error.message);
  }
}

/* ------------------------------------------------------------------ wiring */

$("#refresh").onclick = () => refresh(true);
$("#mark-all").onclick = () => call("/api/seen", { all: true }).then(apply).catch(() => {});
$("#settings-toggle").onclick = () => {
  settingsOpen = !settingsOpen;
  $("#settings").hidden = !settingsOpen || !state.status.key_configured;
  if (settingsOpen) $("#settings").scrollIntoView({ behavior: "smooth", block: "start" });
};
$("#settings-close").onclick = () => { settingsOpen = false; $("#settings").hidden = true; };

for (const input of document.querySelectorAll("[data-config]")) {
  const key = input.dataset.config;
  const commit = () => saveConfig({ [key]: input.type === "checkbox" ? input.checked : input.value });
  if (input.type === "checkbox") input.onchange = commit;
  else {
    input.onchange = commit;
    input.onkeydown = (event) => { if (event.key === "Enter") input.blur(); };
  }
}

$("#key-form").onsubmit = async (event) => {
  event.preventDefault();
  const input = $("#key-input");
  const error = $("#key-error");
  error.hidden = true;
  const key = input.value.trim();
  if (!key) return;
  const button = event.target.querySelector("button");
  button.disabled = true;
  button.textContent = "Verifying…";
  try {
    apply(await call("/api/key", { key }));
    input.value = "";
    toast("Key verified", "good");
    refresh(true);
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  } finally {
    button.disabled = false;
    button.textContent = "Verify & save";
  }
};

function highlightFromHash() {
  const match = /meeting=([\w-]+)/.exec(location.hash);
  if (!match) return;
  const node = document.getElementById("m-" + match[1]);
  if (node) {
    node.scrollIntoView({ behavior: "smooth", block: "center" });
    node.animate([{ boxShadow: "0 0 0 0 rgba(255,180,84,.7)" },
                  { boxShadow: "0 0 0 14px rgba(255,180,84,0)" }], { duration: 1200 });
  }
}

call("/api/state").then((data) => {
  apply(data);
  highlightFromHash();
}).catch((error) => toast("Cannot reach the daemon", "bad", error.message));

setInterval(() => { if (!busy && !document.hidden) refresh(false); }, 5000);
window.addEventListener("hashchange", highlightFromHash);
