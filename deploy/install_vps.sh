#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/arb-bot}"
SERVICE_USER="${SERVICE_USER:-arb-bot}"
REPO_URL="${REPO_URL:-https://github.com/muhtadiboreai3-gif/Arb-bot.git}"

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo bash deploy/install_vps.sh" >&2
  exit 1
fi

apt-get update
apt-get install -y git python3 python3-venv python3-pip
id "$SERVICE_USER" >/dev/null 2>&1 || useradd --system --create-home --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
if [[ ! -d "$APP_DIR/.git" ]]; then
  git clone "$REPO_URL" "$APP_DIR"
else
  git -C "$APP_DIR" fetch origin
  git -C "$APP_DIR" checkout main
  git -C "$APP_DIR" pull --ff-only origin main
fi
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" "$APP_DIR/state" "$APP_DIR/docs"
install -m 0644 "$APP_DIR/deploy/arb-bot.service" /etc/systemd/system/arb-bot.service
install -m 0644 "$APP_DIR/deploy/arb-ws.service" /etc/systemd/system/arb-ws.service
if [[ ! -f /etc/arb-bot.env ]]; then
  install -m 0600 "$APP_DIR/deploy/arb-bot.env.example" /etc/arb-bot.env
  chown root:"$SERVICE_USER" /etc/arb-bot.env
  echo "Edit /etc/arb-bot.env and add Telegram/API settings before starting services."
fi
chown -R "$SERVICE_USER":"$SERVICE_USER" "$APP_DIR"
systemctl daemon-reload
echo "Install complete. Configure /etc/arb-bot.env, then run:"
echo "  systemctl enable --now arb-bot.service arb-ws.service"
