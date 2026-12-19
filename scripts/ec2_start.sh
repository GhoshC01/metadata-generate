#!/usr/bin/env bash
# Start MetaFile API on EC2 (foreground)
# Usage: bash scripts/ec2_start.sh
#
# NOTE: Do not `source .env` — values like API_KEY=...$i... break under `set -u`.
# The FastAPI app loads .env itself via pydantic-settings.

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

# Safe read of simple KEY=VALUE lines (no shell expansion)
read_env() {
  local key="$1"
  local default="${2:-}"
  local line
  line="$(grep -E "^${key}=" .env | tail -n 1 || true)"
  if [[ -z "$line" ]]; then
    printf '%s' "$default"
    return
  fi
  local value="${line#*=}"
  # Strip surrounding single/double quotes if present
  if [[ "$value" == \"*\" && "$value" == *\" ]]; then
    value="${value:1:${#value}-2}"
  elif [[ "$value" == \'*\' && "$value" == *\' ]]; then
    value="${value:1:${#value}-2}"
  fi
  printf '%s' "$value"
}

PORT="$(read_env APP_PORT 5006)"
HOST="$(read_env APP_HOST 0.0.0.0)"
[[ -n "$PORT" ]] || PORT=5006
[[ -n "$HOST" ]] || HOST=0.0.0.0

echo "Starting MetaFile on http://${HOST}:${PORT}"
echo "UI:  http://<EC2_PUBLIC_IP>:${PORT}/"
echo "Docs: http://<EC2_PUBLIC_IP>:${PORT}/docs"
echo "Press Ctrl+C to stop"
exec uvicorn app.main:app --host "$HOST" --port "$PORT" --workers 1
