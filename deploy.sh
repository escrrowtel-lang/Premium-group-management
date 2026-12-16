#!/usr/bin/env bash
# Install or update the bot on Ubuntu. Usage: sudo bash deploy.sh
set -euo pipefail

APP_DIR=/opt/premiumbot
ENV_FILE=/etc/premiumbot.env
SERVICE=premiumbot
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo bash deploy.sh" >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y rsync ca-certificates software-properties-common

PY=""
for candidate in python3.13 python3.12; do
    if command -v "$candidate" >/dev/null; then PY="$candidate"; break; fi
done
if [[ -z $PY ]]; then
    if ! apt-get install -y python3.12 python3.12-venv; then
        add-apt-repository -y ppa:deadsnakes/ppa
        apt-get update -y
        apt-get install -y python3.12 python3.12-venv
    fi
    PY=python3.12
fi
"$PY" -c 'import ensurepip' 2>/dev/null || apt-get install -y "${PY}-venv"

id -u "$SERVICE" >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$SERVICE"
mkdir -p "$APP_DIR/data"
rsync -a --delete \
    --exclude .git --exclude data --exclude .venv --exclude .env --exclude __pycache__ \
    "$SRC_DIR"/ "$APP_DIR"/

if [[ ! -f $ENV_FILE ]]; then
    read -rsp "BOT_TOKEN (from @BotFather, hidden): " BOT_TOKEN; echo
    read -rp "ADMIN_ID (your numeric Telegram ID): " ADMIN_ID
    [[ $BOT_TOKEN == *:* && $ADMIN_ID =~ ^[0-9]+$ ]] || { echo "Invalid values." >&2; exit 1; }
    (umask 077; printf 'BOT_TOKEN=%s\nADMIN_ID=%s\n' "$BOT_TOKEN" "$ADMIN_ID" > "$ENV_FILE")
fi

"$PY" -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

chown -R root:root "$APP_DIR"
chmod -R u=rwX,go=rX "$APP_DIR"
chown -R "$SERVICE:$SERVICE" "$APP_DIR/data"
chmod 700 "$APP_DIR/data"

install -m 644 "$APP_DIR/deploy/premiumbot.service" "/etc/systemd/system/$SERVICE.service"
systemctl daemon-reload
systemctl enable "$SERVICE"
systemctl restart "$SERVICE"
sleep 5
if systemctl is-active --quiet "$SERVICE"; then
    echo "✅ Bot is running. Logs: journalctl -u $SERVICE -f"
else
    echo "❌ Service failed to start:" >&2
    journalctl -u "$SERVICE" -n 30 --no-pager >&2
    exit 1
fi
