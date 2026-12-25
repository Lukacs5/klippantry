#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
DATA="$HOME/.local/share/klippantry"
SITE=/etc/nginx/sites-enabled/klippantry
UNIT=/etc/systemd/system/klippantry.service
COPY=/var/lib/klippantry
if [ -d "$(dirname "$SITE")" ]; then
  python3 -m klippantry.weblink "$(dirname "$SITE")" --remove || true
fi
if [ -f "$SITE" ] && [ ! -L "$SITE" ] && grep -qx '# Managed by Klippantry' "$SITE"; then
  sudo rm -f "$SITE"
  if systemctl is-active --quiet nginx; then
    sudo nginx -t && sudo systemctl reload nginx
  fi
fi
if [ -f "$UNIT" ] && grep -q '^Description=Klippantry,' "$UNIT"; then
  sudo systemctl disable --now klippantry
  sudo rm -f "$UNIT"
  sudo systemctl daemon-reload
fi
if [ -f "$COPY/.managed" ]; then
  sudo rm -rf "$COPY/web"
  sudo rm -f "$COPY/.managed"
  sudo rmdir "$COPY" 2>/dev/null || true
fi
if [ -f "$DATA/integration.json" ]; then python3 -m klippantry.setup "$DATA" --remove; fi
echo "Kept your add-ons, configuration and saved data in $DATA."
