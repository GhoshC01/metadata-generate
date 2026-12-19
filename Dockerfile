FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_PORT=5006

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-mar \
    tesseract-ocr-hin \
    tesseract-ocr-eng \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY app ./app
COPY .env.example .

RUN mkdir -p /app/data/jobs /app/data/uploads /app/data/temp \
        /app/data/inbox /app/data/processing /app/data/completed \
        /app/data/failed /app/data/ocr \
    && chmod 700 /app/data /app/data/jobs /app/data/uploads /app/data/temp \
        /app/data/inbox /app/data/processing /app/data/completed \
        /app/data/failed /app/data/ocr

EXPOSE 5006

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${APP_PORT:-5006} --workers 1"]
