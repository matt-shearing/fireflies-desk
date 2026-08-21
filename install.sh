#!/usr/bin/env bash
# Install fireflies-desk: CLI, service, web app entry, and the Omarchy bar plugin.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ID="contra.fireflies"
PLUGIN_DIR="$HOME/.config/omarchy/plugins/$PLUGIN_ID"
UNIT="$HOME/.config/systemd/user/fireflies-desk.service"
DESKTOP="$HOME/.local/share/applications/fireflies-desk.desktop"
ICON="$HOME/.local/share/icons/hicolor/scalable/apps/fireflies-desk.svg"

NO_PLUGIN=0
for arg in "$@"; do
  case "$arg" in
    --no-plugin) NO_PLUGIN=1 ;;
    -h | --help)
      cat <<'USAGE'
usage: install.sh [--no-plugin]

  --no-plugin   skip the Omarchy bar applet (CLI, service and web app only)
USAGE
      exit 0
      ;;
    *) echo "unknown option: $arg" >&2; exit 1 ;;
  esac
done

say() { printf '  %s\n' "$*"; }
step() { printf '\n\033[1m%s\033[0m\n' "$*"; }

export ROOT
PORT="$(python3 - <<'PY'
import json, os, sys
sys.path.insert(0, os.environ["ROOT"])
from fireflies_desk import config
print(config.load()["port"])
PY
)"
export PORT

step "CLI"
mkdir -p "$HOME/.local/bin"
ln -sfn "$ROOT/bin/fireflies-desk" "$HOME/.local/bin/fireflies-desk"
say "$HOME/.local/bin/fireflies-desk -> $ROOT/bin/fireflies-desk"

step "Icon and web app entry"
mkdir -p "$(dirname "$ICON")" "$(dirname "$DESKTOP")"
install -m 644 "$ROOT/share/fireflies-desk.svg" "$ICON"
sed -e "s|__PORT__|$PORT|g" -e "s|__CLI__|$HOME/.local/bin/fireflies-desk|g" \
  "$ROOT/share/fireflies-desk.desktop" > "$DESKTOP"
chmod 644 "$DESKTOP"
command -v update-desktop-database >/dev/null && update-desktop-database "$(dirname "$DESKTOP")" 2>/dev/null || true
say "$DESKTOP (http://127.0.0.1:$PORT/)"

step "Service"
mkdir -p "$(dirname "$UNIT")"
sed "s|__ROOT__|$ROOT|g" "$ROOT/systemd/fireflies-desk.service" > "$UNIT"
systemctl --user daemon-reload
systemctl --user enable --now fireflies-desk.service
sleep 1
systemctl --user is-active --quiet fireflies-desk.service &&
  say "running on http://127.0.0.1:$PORT/" ||
  { echo "  service failed to start:"; systemctl --user status fireflies-desk.service --no-pager | tail -20; }

if ((NO_PLUGIN == 0)) && command -v omarchy >/dev/null; then
  step "Omarchy bar applet"
  SHELL_JSON="$HOME/.config/omarchy/shell.json"
  [[ -f $SHELL_JSON ]] && cp -a "$SHELL_JSON" "$SHELL_JSON.bak.$(date +%s)" && say "backed up shell.json"
  if [[ $ROOT -ef $PLUGIN_DIR ]]; then
    # Already living in the plugin directory (installed with `omarchy plugin add`).
    say "using this checkout in place"
  else
    # Not the running checkout, so a stale copy from an older layout can go.
    rm -rf "$PLUGIN_DIR"
    mkdir -p "$PLUGIN_DIR/omarchy"
    install -m 644 "$ROOT/manifest.json" "$PLUGIN_DIR/manifest.json"
    install -m 644 "$ROOT/LICENSE" "$PLUGIN_DIR/LICENSE"
    install -m 644 "$ROOT/omarchy/Panel.qml" "$ROOT/omarchy/Model.js" "$ROOT/omarchy/README.md" \
      "$PLUGIN_DIR/omarchy/"
  fi
  omarchy plugin validate "$PLUGIN_DIR"
  omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true
  if omarchy plugin list 2>/dev/null | grep -q "$PLUGIN_ID.*enabled"; then
    say "already on the bar"
  else
    omarchy plugin enable "$PLUGIN_ID" --section right --before omarchy.tray >/dev/null 2>&1 ||
      omarchy plugin enable "$PLUGIN_ID" >/dev/null 2>&1 ||
      say "could not enable automatically — run: omarchy plugin enable $PLUGIN_ID"
  fi
  say "$PLUGIN_DIR"
fi

step "Done"
if fireflies-desk status 2>/dev/null | grep -q "api key     : MISSING"; then
  say "Next: open the web app and paste your Fireflies API key"
  say "  app.fireflies.ai -> Integrations -> Fireflies API"
  say "  then: fireflies-desk open      (or click the bar icon)"
else
  say "fireflies-desk status"
fi
