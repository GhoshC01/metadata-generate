# PDF Metadata Extraction API

Upload **one PDF** → OCR every page → embeddings + semantic retrieval → LLM analysis → return **exactly one** metadata record with **11 fields**.

Designed for Marathi / Hindi / English administrative documents (scanned, digital, mixed), including handwritten government files. Uses your existing **Ollama** server — no local duplicate LLM/embedding downloads.

## EC2 quick start (Ubuntu)

Full guide: [EC2.md](EC2.md)

```bash
git clone https://github.com/GhoshC01/metadata-generate.git
cd metadata-generate
bash scripts/ec2_setup.sh
nano .env          # set API_KEY + OLLAMA_BASE_URL=http://127.0.0.1:11434
bash scripts/ec2_start.sh
# or persistent:
# sudo bash scripts/install_systemd.sh
```

Open `http://<EC2_PUBLIC_IP>:5005/` → Unlock with `API_KEY` from `.env`.

Ensure Ollama has `llama3.1:latest` and `bge-m3:latest`.

## Architecture

```
POST /api/metadata  (202 + job_id)
        │
        ▼
   SQLite job + page checkpoints
        │
        ▼
 PDF (PyMuPDF) → digital text or OCR (Tesseract / Chitrapathak-2)
        │
        ▼
 token-aware chunks → bge-m3 embeddings (Ollama /api/embed)
        │
        ▼
 hybrid retrieval (semantic + labels + layout spread)
        │
        ▼
 multi-stage llama3.1 extraction (Ollama /api/chat)
        │
        ▼
 evidence validation → 11-field JSON
        │
        ▼
 GET /api/metadata/{job_id}
```

### Project layout

```
app/
  main.py                 # FastAPI entry
  config.py               # .env settings
  api/                    # routes + auth
  schemas/                # Pydantic models
  services/
    pdf_service.py
    ocr_service.py
    embedding_service.py
    retrieval_service.py
    ollama_service.py
    metadata_service.py
    validation_service.py
  workers/processor.py    # background jobs + resume
  database/db.py          # SQLite persistence
  utils/
tests/
Dockerfile
docker-compose.yml
.env.example
postman_collection.json
```

## Metadata fields

| Field | Source |
|-------|--------|
| Department Name | AI + OCR evidence |
| Sub Department Name | AI + OCR evidence |
| Folder Name | `null` (not sent in upload body) |
| FILE NAME | Uploaded filename |
| File No | Deterministic + validated |
| Keyword | 3–5 primary keywords |
| Year | Calendar / financial year |
| additional key words | Up to 10 secondary |
| Category Name | Dynamic from document purpose |
| Page No | Total PDF pages |
| RECORD NO | Only when evidenced |

Missing facts return `null`. OCR text is **not** returned in the API response.

## Requirements

- Python **3.11+** (3.12 recommended)
- Tesseract with `mar`, `hin`, `eng` (CPU OCR)
- Ollama with `llama3.1:latest` and `bge-m3:latest`
- Optional: CUDA + PyTorch + `transformers` for Chitrapathak-2 GPU OCR

## Configuration

Copy `.env.example` → `.env`:

```bash
cp .env.example .env
```

Important variables:

| Variable | Purpose |
|----------|---------|
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` on same EC2; HTTPS for remote |
| `LLM_MODEL` | `llama3.1:latest` |
| `EMBEDDING_MODEL` | `bge-m3:latest` |
| `OCR_ENGINE` | `auto` \| `tesseract` \| `chitrapathak` |
| `API_KEY` | Required for protected endpoints |
| `MAX_WORKERS` | Keep `1` unless you have capacity for multiple jobs |

Do **not** commit `.env`.

## Local Mac install

```bash
brew install tesseract tesseract-lang
# ensure mar/hin/eng traineddata are present

cd metadata_api
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# edit .env — set API_KEY and OLLAMA_BASE_URL

export API_KEY=$(python -c 'import secrets; print(secrets.token_urlsafe(32))')
# or put API_KEY into .env

uvicorn app.main:app --host 127.0.0.1 --port 5005 --workers 1
```

Web UI: [http://127.0.0.1:5005/](http://127.0.0.1:5005/)  
Swagger: [http://127.0.0.1:5005/docs](http://127.0.0.1:5005/docs)

The UI shows upload, sidebar file list, live processing %, and failed jobs. Enter your `API_KEY` in the sidebar.

## Ubuntu EC2 install

```bash
sudo apt-get update
sudo apt-get install -y python3.12 python3.12-venv tesseract-ocr \
  tesseract-ocr-mar tesseract-ocr-hin tesseract-ocr-eng \
  libgl1 libglib2.0-0

cd /opt/metadata_api   # or your clone path
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# On the same host as Ollama:
# OLLAMA_BASE_URL=http://127.0.0.1:11434
# Set a strong API_KEY

uvicorn app.main:app --host 127.0.0.1 --port 5005 --workers 1
```

Place the API behind nginx/TLS and keep Ollama private. Prefer HTTPS when the API talks to a remote Ollama over the network.

### GPU OCR (optional)

```bash
pip install torch transformers accelerate pillow torchvision
# OCR_ENGINE=chitrapathak   or leave OCR_ENGINE=auto
```

## Docker

```bash
cp .env.example .env
# set API_KEY and OLLAMA_BASE_URL (host.docker.internal for host Ollama)

docker compose up --build -d
```

## API usage

### Submit

```bash
curl -H "X-API-Key: $API_KEY" \
  -F "file=@document.pdf" \
  http://127.0.0.1:5005/api/metadata
```

Response (`202`):

```json
{
  "success": true,
  "job_id": "…",
  "status": "queued",
  "message": "PDF processing started"
}
```

### Poll

```bash
curl -H "X-API-Key: $API_KEY" \
  http://127.0.0.1:5005/api/metadata/JOB_ID
```

### Other endpoints

| Method | Path | Auth |
|--------|------|------|
| GET | `/api/health` | No |
| GET | `/api/jobs` | Yes |
| POST | `/api/metadata/{job_id}/retry` | Yes |

Import `postman_collection.json` into Postman for the same flows.

## Background processing + folder queue

Upload API returns **202 immediately** and never waits for OCR/LLM. Jobs keep draining from a queue until every PDF is finished.

Folder layout under `data/`:

| Folder | Meaning |
|--------|---------|
| `inbox/` | Newly uploaded / dropped PDFs waiting in queue |
| `processing/` | PDF currently being processed |
| `completed/` | Finished PDF + `{name}.pdf.metadata.json` sidecar |
| `failed/` | Failed PDFs (retry moves them back to inbox) |
| `ocr/` | One temporary OCR JSON per job — **deleted after final metadata** |

You can also drop PDFs directly into `data/inbox/`; the watcher picks them up every `INBOX_POLL_SECONDS`.

- Jobs persist in SQLite (`data/jobs.db`)
- Page OCR is checkpointed + mirrored to `data/ocr/{job_id}.json`
- After metadata succeeds, OCR file + DB page text are deleted automatically
- Failed jobs keep OCR for retry
- Stages: `queued` → `ocr` → `embedding` → `retrieval` → `llm` → `validation` → `completed`

## Testing

```bash
source .venv/bin/activate
pytest -q                 # unit + mocked Ollama API tests
python smoke.py           # same suite

# Live Ollama (only when configured and reachable):
RUN_OLLAMA_INTEGRATION=1 pytest -q -m integration
```

Mocked tests **do not** call your EC2 Ollama. Live integration is skipped unless `RUN_OLLAMA_INTEGRATION=1`.

## Security notes

- API key required on job endpoints
- PDF header + size validation
- Path-safe filenames
- Password-protected PDFs rejected
- Document text treated as untrusted (prompt injection ignored)
- Temp page images deleted after OCR
- No external AI providers — Ollama only

## Legacy scripts

`bge_metadata.py` and `vision.py` are retained as reference adapters from the original prototype. Prefer the `app/` package for all new work.
