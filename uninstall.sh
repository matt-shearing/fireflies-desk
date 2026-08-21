#!/usr/bin/env bash
# Reverse install.sh. Leaves downloaded Markdown and the API key alone.
set -euo pipefail

say() { printf '  %s\n' "$*"; }

systemctl --user disable --now fireflies-desk.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/fireflies-desk.service"
systemctl --user daemon-reload
say "service removed"

rm -f "$HOME/.local/bin/fireflies-desk" \
      "$HOME/.local/share/applications/fireflies-desk.desktop" \
      "$HOME/.local/share/icons/hicolor/scalable/apps/fireflies-desk.svg"
say "CLI, desktop entry and icon removed"

if command -v omarchy >/dev/null; then
  omarchy plugin remove contra.fireflies --yes 2>/dev/null ||
    rm -rf "$HOME/.config/omarchy/plugins/contra.fireflies"
  say "bar applet removed"
fi

cat <<EOF

Left in place on purpose:
  ~/.local/share/fireflies-desk/   download ledger
  ~/.local/state/fireflies-desk/   applet state + log
  ~/.config/fireflies-desk/        settings
  ~/.config/fireflies-desk/env     your API key
  every Markdown file you downloaded
EOF
