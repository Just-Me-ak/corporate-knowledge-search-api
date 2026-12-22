FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv

# catdoc — старый формат .doc; ocrmypdf + tesseract — распознавание сканов
RUN apt-get update && apt-get install -y --no-install-recommends \
        catdoc ocrmypdf tesseract-ocr-rus tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY config ./config
COPY admin ./admin

# --- тесты: docker compose --profile test run --rm tests ---
FROM base AS test
COPY requirements-dev.txt pytest.ini ./
RUN pip install -r requirements-dev.txt
COPY tests ./tests
CMD ["pytest", "-q", "-m", "integration or not integration"]

# --- рабочий образ (api / worker / mcp / bot) ---
FROM base AS app
RUN useradd -m kb && mkdir -p /data && chown kb /data
USER kb
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
