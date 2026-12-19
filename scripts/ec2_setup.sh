#!/usr/bin/env bash
# Ubuntu EC2 one-time setup for metadata-generate
# Usage:
#   git clone https://github.com/GhoshC01/metadata-generate.git
#   cd metadata-generate
#   bash scripts/ec2_setup.sh

set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"

echo "==> Updating apt packages"
sudo apt-get update -y
sudo apt-get install -y \
  python3 \
  python3-venv \
  python3-pip \
  tesseract-ocr \
  tesseract-ocr-mar \
  tesseract-ocr-hin \
  tesseract-ocr-eng \
  libgl1 \
  libglib2.0-0 \
  curl \
  git

PYTHON_BIN="$(command -v python3.12 || command -v python3.11 || command -v python3)"
echo "==> Using Python: $PYTHON_BIN ($("$PYTHON_BIN" --version))"

echo "==> Creating virtualenv"
"$PYTHON_BIN" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt

if [[ ! -f .env ]]; then
  echo "==> Creating .env from .env.example"
  cp .env.example .env
  # Generate a strong API key if empty
  if grep -q '^API_KEY=$' .env || grep -q '^API_KEY=$' .env; then
    KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
    # Replace first empty API_KEY=
    if grep -q '^API_KEY=' .env; then
      sed -i "s|^API_KEY=.*|API_KEY=${KEY}|" .env
    else
      echo "API_KEY=${KEY}" >> .env
    fi
    echo "==> Generated API_KEY (saved in .env). Copy it for the UI Unlock box."
    echo "    API_KEY=${KEY}"
  fi
else
  echo "==> .env already exists — leaving it unchanged"
fi

# Sensible EC2 defaults when Ollama runs on the same machine
if grep -q '^OLLAMA_BASE_URL=$' .env 2>/dev/null; then
  sed -i 's|^OLLAMA_BASE_URL=.*|OLLAMA_BASE_URL=http://127.0.0.1:11434|' .env
fi
if ! grep -q '^OLLAMA_BASE_URL=' .env; then
  echo 'OLLAMA_BASE_URL=http://127.0.0.1:11434' >> .env
fi

mkdir -p data/inbox data/processing data/completed data/failed data/ocr data/temp data/uploads data/jobs
chmod 700 data data/inbox data/processing data/completed data/failed data/ocr data/temp data/uploads data/jobs || true

echo ""
echo "==> Setup complete"
echo "Next:"
echo "  1) Edit .env if needed:  nano .env"
echo "     - OLLAMA_BASE_URL=http://127.0.0.1:11434   (same EC2 as Ollama)"
echo "     - LLM_MODEL=llama3.1:latest"
echo "     - EMBEDDING_MODEL=bge-m3:latest"
echo "     - API_KEY=..."
echo "  2) Ensure Ollama models exist:"
echo "       curl -s http://127.0.0.1:11434/api/tags"
echo "       ollama pull llama3.1:latest"
echo "       ollama pull bge-m3:latest"
echo "  3) Start:"
echo "       bash scripts/ec2_start.sh"
echo "  Or install systemd service:"
echo "       sudo bash scripts/install_systemd.sh"
echo ""
