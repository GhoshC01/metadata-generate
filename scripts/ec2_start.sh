#!/usr/bin/env bash
# Start MetaFile API on EC2 (foreground)
# Usage: bash scripts/ec2_start.sh

set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"

if [[ ! -d .venv ]]; then
  echo "Missing .venv. Run: bash scripts/ec2_setup.sh"
  exit 1
fi
if [[ ! -f .env ]]; then
  echo "Missing .env. Run: bash scripts/ec2_setup.sh"
  exit 1
fi

# shellcheck disable=SC1091
source .venv/bin/activate
set -a
# shellcheck disable=SC1091
source .env
set +a

PORT="${APP_PORT:-5005}"
HOST="${APP_HOST:-0.0.0.0}"

echo "Starting MetaFile on http://${HOST}:${PORT}"
echo "UI:  http://<EC2_PUBLIC_IP>:${PORT}/"
echo "Docs: http://<EC2_PUBLIC_IP>:${PORT}/docs"
echo "Press Ctrl+C to stop"
exec uvicorn app.main:app --host "$HOST" --port "$PORT" --workers 1
