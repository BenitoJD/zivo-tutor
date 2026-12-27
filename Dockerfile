# Zivo production image: cloud-only speech + cloud LLM through Pi harness.
# Base: Debian bookworm (Python 3.11 matching the local prototype) + Node 22 LTS.
FROM node:22-bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    ZIVO_PYTHON=/app/.venv/bin/python \
    ZIVO_CHROME=/usr/bin/chromium \
    HOME=/data \
    XDG_CACHE_HOME=/data/.cache \
    ZIVO_BACKUP_DIR=/data/backups \
    ZIVO_HOST=0.0.0.0 \
    PORT=8787

RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-venv python3-pip \
      ca-certificates curl git tzdata util-linux passwd \
      ffmpeg tesseract-ocr tesseract-ocr-eng poppler-utils \
      libsndfile1 chromium fonts-dejavu-core fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN python3 -m venv /app/.venv \
    && /app/.venv/bin/python -m pip install --upgrade pip wheel \
    && /app/.venv/bin/python -m pip install -r requirements.txt

COPY harness/package.json harness/package-lock.json ./harness/
RUN cd harness && npm ci --ignore-scripts --no-audit --no-fund

COPY . .
RUN chmod -R a+rX /app \
    && groupadd --system --gid 10001 zivo \
    && useradd --system --uid 10001 --gid zivo --home-dir /data --shell /usr/sbin/nologin zivo \
    && mkdir -p /app/harness/work /data/backups /data/.cache \
    && chown -R zivo:zivo /app/harness/work /app/harness/agent /data \
    && chmod +x /app/deploy/docker-entrypoint.sh

EXPOSE 8787
HEALTHCHECK --interval=15s --timeout=8s --start-period=25s --retries=5 \
  CMD curl -fsS http://127.0.0.1:8787/api/ready >/dev/null || exit 1
ENTRYPOINT ["/app/deploy/docker-entrypoint.sh"]
CMD ["/app/.venv/bin/python", "/app/tutor_app.py"]
