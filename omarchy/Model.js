.pragma library

// Bar chip glyphs (Material Design set, present in JetBrainsMono Nerd Font).
var GLYPH_IDLE = "\u{F05CB}"    // account-voice: meetings, nothing waiting
var GLYPH_NEW = "\u{F044B}"     // rec badge: recordings you have not looked at
var GLYPH_DOWN = "\u{F0687}"    // inbox: daemon not running / no key

// The bar's PATH starts with $OMARCHY_PATH/bin, so a bare command name would
// never reach ~/.local/bin. Absolute path first, PATH only as a fallback.
function cli(args) {
  var script = 'if [ -x "$HOME/.local/bin/fireflies-desk" ]; then ' +
               'exec "$HOME/.local/bin/fireflies-desk" "$@"; ' +
               'else exec fireflies-desk "$@"; fi'
  return ["bash", "-c", script, "fireflies-desk"].concat(args)
}

function daemonCommand() {
  return ["systemctl", "--user", "is-active", "fireflies-desk.service"]
}

function startDaemonCommand() {
  return ["systemctl", "--user", "start", "fireflies-desk.service"]
}

function emptyState() {
  return {
    unseen: 0,
    total: 0,
    lastPoll: "",
    lastPollOk: null,
    lastError: "",
    keyConfigured: false,
    downloadDir: "",
    url: "http://127.0.0.1:8787/",
    meetings: []
  }
}

function parseState(text) {
  var out = emptyState()
  var raw = String(text || "").trim()
  if (raw === "") return out
  try {
    var data = JSON.parse(raw)
    out.unseen = Number(data.unseen || 0)
    out.total = Number(data.total || 0)
    out.lastPoll = String(data.last_poll || "")
    out.lastPollOk = data.last_poll_ok
    out.lastError = String(data.last_error || "")
    out.keyConfigured = !!data.key_configured
    out.downloadDir = String(data.download_dir || "")
    out.url = String(data.url || out.url)
    out.meetings = Array.isArray(data.meetings) ? data.meetings : []
  } catch (e) {
    // A half-written file is momentary; the next change event brings the rest.
  }
  return out
}

function glyph(state, daemonActive) {
  if (!daemonActive || !state.keyConfigured) return GLYPH_DOWN
  return state.unseen > 0 ? GLYPH_NEW : GLYPH_IDLE
}

function relative(iso) {
  if (!iso) return "never"
  var then = Date.parse(iso)
  if (isNaN(then)) return "never"
  var seconds = Math.round((Date.now() - then) / 1000)
  if (seconds < 90) return "just now"
  if (seconds < 3600) return Math.round(seconds / 60) + " min ago"
  if (seconds < 86400) return Math.round(seconds / 3600) + " h ago"
  return Math.round(seconds / 86400) + " d ago"
}

function countLabel(unseen) {
  if (unseen <= 0) return "Nothing new"
  return unseen + (unseen === 1 ? " new recording" : " new recordings")
}

function heroMeta(state, daemonActive) {
  if (!daemonActive) return "Service stopped"
  if (!state.keyConfigured) return "API key needed"
  if (state.lastPollOk === false) return "Last check failed"
  return countLabel(state.unseen) + " · checked " + relative(state.lastPoll)
}

function heroDetail(state, daemonActive) {
  if (!daemonActive) return "OFF"
  if (!state.keyConfigured) return "KEY"
  if (state.lastPollOk === false) return "ERR"
  return state.unseen > 0 ? String(state.unseen) : "OK"
}

function tooltip(state, daemonActive) {
  if (!daemonActive)
    return "Fireflies · service stopped\nClick to open the panel"
  if (!state.keyConfigured)
    return "Fireflies · no API key yet\nClick, then Set up"
  if (state.lastPollOk === false)
    return "Fireflies · last check failed\n" + (state.lastError || "")
  var line = countLabel(state.unseen) + "\nChecked " + relative(state.lastPoll)
  if (state.unseen > 0) line += "\nRight-click saves the newest"
  return "Fireflies · " + line
}

function savedKinds(meeting) {
  var got = (meeting && meeting.downloaded) || {}
  var kinds = []
  if (got.transcript) kinds.push("transcript")
  if (got.summary) kinds.push("summary")
  return kinds
}

function rowIcon(meeting) {
  var saved = savedKinds(meeting)
  if (saved.length === 2) return "✓"      // ✓ both files on disk
  if (saved.length === 1) return "½"      // ½ one of the two
  return meeting && meeting.seen ? "·" : "●"
}

function rowLabel(meeting) {
  if (!meeting) return ""
  var title = String(meeting.title || "Untitled meeting")
  if (title.length > 44) title = title.slice(0, 43).trim() + "…"
  return title
}

function rowTooltip(meeting) {
  if (!meeting) return ""
  var lines = [String(meeting.title || "Untitled meeting")]
  lines.push([meeting.when, meeting.duration].filter(Boolean).join(" · "))
  var saved = savedKinds(meeting)
  lines.push(saved.length ? "Saved: " + saved.join(" + ") : "Not saved yet")
  lines.push("Click saves both · right-click marks it seen")
  return lines.join("\n")
}
