# EC2 deploy (Ubuntu)

Clone → setup → start. Ollama should already be on this machine (or set a reachable URL).

## 1) Clone

```bash
sudo apt-get update -y
sudo apt-get install -y git
git clone https://github.com/GhoshC01/metadata-generate.git
cd metadata-generate
```

## 2) One-time setup

```bash
bash scripts/ec2_setup.sh
```

This installs Python, Tesseract (`mar`/`hin`/`eng`), creates `.venv`, installs pip packages, and creates `.env` with a generated `API_KEY`.

## 3) Configure `.env`

```bash
nano .env
```

Minimum for same-EC2 Ollama:

```bash
APP_PORT=5006
OLLAMA_BASE_URL=http://127.0.0.1:11434
LLM_MODEL=llama3.1:latest
EMBEDDING_MODEL=bge-m3:latest
API_KEY='your-strong-key'
# If the key contains $ or !, keep single quotes (required).
OCR_ENGINE=auto
OCR_LANGUAGES=mar+hin+eng
MAX_INBOX_PDFS=15
UPLOAD_INTERVAL_SECONDS=1
UI_SESSION_HOURS=8
```

Check models:

```bash
curl -s http://127.0.0.1:11434/api/tags
# if missing:
ollama pull llama3.1:latest
ollama pull bge-m3:latest
```

## 4) Start (foreground)

```bash
bash scripts/ec2_start.sh
```

## 5) Start on boot (recommended)

```bash
sudo bash scripts/install_systemd.sh
```

Useful commands:

```bash
sudo systemctl status metadata-api
sudo systemctl restart metadata-api
sudo journalctl -u metadata-api -f
```

## 6) Open in browser

- UI: `http://<EC2_PUBLIC_IP>:5006/`
- Swagger: `http://<EC2_PUBLIC_IP>:5006/docs`

AWS Security Group: allow inbound **TCP 5006** from your IP (or put nginx/TLS in front).

Unlock the UI with the same `API_KEY` from `.env`.

## Folders on disk

```text
data/inbox/        waiting PDFs
data/processing/   in progress
data/completed/    done + metadata sidecar
data/failed/       failed PDFs
data/ocr/          temporary OCR (deleted after metadata)
```

## Update code later

```bash
cd ~/metadata-generate   # or your clone path
git pull
source .venv/bin/activate
pip install -r requirements.txt
sudo systemctl restart metadata-api
```

## Do not commit secrets

Never commit `.env`. Only `.env.example` is in git.
