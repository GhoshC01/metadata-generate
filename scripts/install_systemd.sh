#!/usr/bin/env bash
# Install systemd service so the API starts on boot
# Usage: sudo bash scripts/install_systemd.sh

set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo bash scripts/install_systemd.sh"
  exit 1
fi

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SERVICE_USER="${SUDO_USER:-ubuntu}"
PORT="$(grep -E '^APP_PORT=' "$APP_DIR/.env" 2>/dev/null | cut -d= -f2 || true)"
PORT="${PORT:-5005}"

cat >/etc/systemd/system/metadata-api.service <<EOF
[Unit]
Description=PDF Metadata Extraction API
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
WorkingDirectory=${APP_DIR}
EnvironmentFile=${APP_DIR}/.env
ExecStart=${APP_DIR}/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1
Restart=always
RestartSec=5
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable metadata-api
systemctl restart metadata-api
systemctl --no-pager --full status metadata-api || true

echo ""
echo "Service installed: metadata-api"
echo "  sudo systemctl status metadata-api"
echo "  sudo systemctl restart metadata-api"
echo "  sudo journalctl -u metadata-api -f"
echo "Open security group TCP ${PORT} if you need public UI access."
