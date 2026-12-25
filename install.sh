#!/usr/bin/env bash
# Run again to add printers. Existing ids, names and data stay in place.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
DATA="$HOME/.local/share/klippantry"
SITE=/etc/nginx/sites-enabled/klippantry
UNIT=/etc/systemd/system/klippantry.service
COPY=/var/lib/klippantry
PORT=7177 BACKEND=7178 ANSWER=ask HTTPS=0 TERMINAL=1
stop() { echo "$1" >&2; exit 1; }
yes_no() {
  local answer="$ANSWER"
  if [ "$answer" = ask ]; then
    [ -t 0 ] || return 1
    read -r -p "$1 [Y/n] " answer
  fi
  [[ "${answer:-y}" =~ ^[Yy] ]]
}

if [ -f "$SITE" ] && grep -qx '# Managed by Klippantry' "$SITE"; then
  PORT="$(awk '/^ +listen [0-9]/ { sub(/;$/, "", $2); print $2; exit }' "$SITE")"
  PORT="${PORT:-7177}"
  if grep -q '^ *ssl_certificate ' "$SITE"; then HTTPS=1; fi
fi
if [ -f "$UNIT" ]; then
  if grep -q ' --no-terminal' "$UNIT"; then TERMINAL=0; fi
  if grep -q ' --cert ' "$UNIT"; then HTTPS=1; fi
fi

while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift ;;
    --https) HTTPS=1 ;;
    --no-terminal) TERMINAL=0 ;;
    --yes) ANSWER=y ;;
    --no) ANSWER=n ;;
    -h|--help)
      echo "Usage: ./install.sh [--port 7177] [--https] [--no-terminal] [--yes|--no]"
      echo "Discover ~/*_data printers. --yes accepts nginx installation, the /klippantry address and the menu and update entries."
      exit 0 ;;
    *) stop "Unknown option: $1" ;;
  esac
  shift
done
[ "$(id -u)" -ne 0 ] || stop "Run this as your normal printer user."
[[ "$PORT" =~ ^[1-9][0-9]{0,4}$ ]] && (( PORT <= 65535 )) || stop "Invalid port."
[ "$PORT" != "$BACKEND" ] || BACKEND=7179
[[ "$DIR$DATA" =~ ^[a-zA-Z0-9_./+-]+$ ]] || stop "Unsupported project or home path."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || stop "Python 3.9 or newer is needed."
[ -f web/index.html ] || stop "Build the Mainsail UI in web/ first."
[ ! -L "$SITE" ] || stop "Refusing to replace a linked site at $SITE."
if [ -e "$SITE" ]; then
  grep -qx '# Managed by Klippantry' "$SITE" || stop "$SITE belongs to another site."
fi
if [ -e "$UNIT" ]; then
  grep -q '^Description=Klippantry,' "$UNIT" || stop "$UNIT belongs to another service."
fi

mkdir -p "$DATA"
chmod 700 "$DATA"
WORK="$(mktemp -d "$DATA/install.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
set --
[ "$ANSWER" != ask ] || set -- --ask
python3 -m klippantry.setup "$DATA" --discover "$WORK/printers.json" "$@"

# Only our previous nginx listener or the old standalone backend may own this port.
command -v ss >/dev/null || stop "Install iproute2 to check listening ports."
OLDPID="$(systemctl show -p MainPID --value klippantry 2>/dev/null || true)"
LEGACY=0
check_port() {
  local port="$1" lines line
  lines="$(sudo ss -H -ltnp "sport = :$port")" || stop "Cannot check port $port."
  [ -n "$lines" ] || return 0
  while IFS= read -r line; do
    if [ -f "$UNIT" ] && [[ "$OLDPID" =~ ^[1-9][0-9]*$ && "$line" == *"pid=$OLDPID,"* ]]; then
      if [ "$port" = "$PORT" ]; then LEGACY=1; fi
    elif [ "$port" = "$PORT" ] && [ -f "$SITE" ] && grep -Eq "^ +listen $port[ ;]" "$SITE" &&
         [[ "$line" == *'"nginx"'* ]]; then
      continue
    else
      stop "Port $port is already taken. No services changed."
    fi
  done <<< "$lines"
}
check_port "$PORT"
check_port "$BACKEND"

if ! command -v nginx >/dev/null && [ ! -x /usr/sbin/nginx ]; then
  yes_no "Install nginx with apt?" || stop "nginx is required."
  sudo apt-get install -y nginx
fi
if [ ! -x .venv/bin/pip ]; then
  python3 -m venv .venv || stop "Install python3-venv and try again."
fi
.venv/bin/pip install --quiet --disable-pip-version-check -r requirements.txt
ROOT="$DIR"
if ! sudo -u www-data test -r "$DIR/web/index.html" ||
   ! unreadable="$(sudo -u www-data find "$DIR/web" ! -readable -print -quit)" ||
   [ -n "$unreadable" ]; then
  ROOT="$COPY"
fi
set --
SCHEME=http
if [ "$HTTPS" = 1 ]; then
  SCHEME=https
  if [ ! -f "$DATA/cert.pem" ]; then
    (umask 077; openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=$(hostname)" \
      -addext "subjectAltName=DNS:$(hostname),DNS:$(hostname).local" \
      -keyout "$DATA/key.pem" -out "$DATA/cert.pem")
  fi
  set -- --cert "$DATA/cert.pem" --key "$DATA/key.pem"
fi
python3 -m klippantry.site "$WORK/printers.json" --root "$ROOT" --port "$PORT" \
  --backend "$BACKEND" "$@" > "$WORK/site"
if [ "$ROOT" = "$COPY" ]; then
  echo "nginx cannot read the build directly. Serving a copy from $COPY/web."
  if [ -e "$COPY/web.new" ] || [ -L "$COPY/web.new" ]; then
    stop "Refusing to overwrite an existing $COPY/web.new."
  fi
  if [ -e "$COPY/web" ] && [ ! -f "$COPY/.managed" ]; then
    stop "Refusing to replace an existing $COPY/web."
  fi
  sudo install -d -m 755 "$COPY"
  sudo cp -R "$DIR/web" "$COPY/web.new"
  sudo chmod -R a+rX "$COPY/web.new"
fi
if [ -f "$SITE" ]; then cp "$SITE" "$WORK/previous"; fi
sudo install -m 644 "$WORK/site" "$SITE"
restore_site() {
  if [ -f "$WORK/previous" ]; then
    sudo install -m 644 "$WORK/previous" "$SITE"
  else
    sudo rm -f "$SITE"
  fi
  if [ "$ROOT" = "$COPY" ]; then sudo rm -rf "$COPY/web.new"; fi
}
if ! sudo nginx -t; then
  restore_site
  stop "nginx rejected the site. Restored the previous configuration."
fi
OPTIONS="--host 127.0.0.1 --port $BACKEND --data $DATA"
[ "$TERMINAL" = 1 ] || OPTIONS="$OPTIONS --no-terminal"
cat > "$WORK/unit" <<UNIT
[Unit]
Description=Klippantry, add-ons for Klipper
After=network-online.target
Wants=network-online.target

[Service]
User=$(id -un)
WorkingDirectory=$DIR
Environment=PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ExecStart=$DIR/.venv/bin/python -m klippantry $OPTIONS
Restart=always
RestartSec=5
Nice=10

[Install]
WantedBy=multi-user.target
UNIT
if [ "$LEGACY" = 1 ]; then sudo systemctl stop klippantry; fi
mv "$WORK/printers.json" "$DATA/printers.json"
sudo install -m 644 "$WORK/unit" "$UNIT"
sudo systemctl daemon-reload
sudo systemctl enable --quiet klippantry
sudo systemctl restart klippantry
for _ in {1..10}; do
  systemctl is-active --quiet klippantry && [ -f "$DATA/auth.json" ] && break
  sleep 1
done
if ! systemctl is-active --quiet klippantry || [ ! -f "$DATA/auth.json" ]; then
  restore_site
  stop "The service did not start. See journalctl -u klippantry -n 50."
fi
if [ "$ROOT" = "$COPY" ]; then
  sudo touch "$COPY/.managed"
  sudo rm -rf "$COPY/web"
  sudo mv "$COPY/web.new" "$COPY/web"
fi
sudo systemctl enable nginx
if ! sudo systemctl reload-or-restart nginx; then
  restore_site
  stop "nginx could not load the site."
fi

# Finding a .local name can take seconds or fail on a weak wireless network, so the
# menu link has the numeric address. The self-made certificate only knows the name.
NAME="$SCHEME://$(hostname).local:$PORT"
ADDRESS="$NAME"
IP="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' || true)"
if [ -n "$IP" ] && [ "$HTTPS" = 0 ]; then ADDRESS="$SCHEME://$IP:$PORT"; fi
SHORT=""
if yes_no "Open Klippantry at http://$(hostname).local/klippantry too? Adds one line to the Mainsail/Fluidd site."; then
  if python3 -m klippantry.weblink "$(dirname "$SITE")" --scheme "$SCHEME" --port "$PORT"; then
    SHORT="http://$(hostname).local/klippantry"
    if [ -n "$IP" ]; then SHORT="http://$IP/klippantry"; fi
  fi
fi
set --
if yes_no "Add a Klippantry link to Mainsail/Fluidd navi.json?"; then set -- --link "$ADDRESS"; fi
if yes_no "Show Klippantry in Moonraker's update manager?"; then set -- "$@" --updates; fi
python3 -m klippantry.setup "$DATA" "$@"
CODE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("setup_code") or "")' "$DATA/auth.json")"
echo "Open $ADDRESS"
[ "$ADDRESS" = "$NAME" ] || echo "  or $NAME"
[ -z "$SHORT" ] || echo "  or $SHORT"
[ -z "$CODE" ] || echo "Setup code for the first visit: $CODE"
[ "$HTTPS" = 0 ] || echo "Your browser will warn once, because the certificate is self-made."
