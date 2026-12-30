# Zivo production image: on-device TinyASR speech recognition + cloud TTS and
# cloud LLM through Pi harness.
# Base: Debian bookworm (Python 3.11 matching the local prototype) + Node 22 LTS.

# Build Telegram's TinyASR native library (Rust C ABI) on the builder stage.
FROM rust:1-bookworm AS tinyasr-builder
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
ARG TINYASR_REV=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
RUN git clone -q --filter=blob:none --no-checkout https://github.com/dkaraush/tinyasr.git src \
    && cd src \
    && git sparse-checkout init --cone \
    && git sparse-checkout set src include web \
    && git checkout -q "${TINYASR_REV}" \
    && sed -i 's/crate-type = \["rlib", "staticlib"\]/crate-type = ["rlib", "staticlib", "cdylib"]/' Cargo.toml \
    && cargo build --release --features c-api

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

# TinyASR runtime: native library from the builder + pinned INT4 language packs.
COPY --from=tinyasr-builder /build/src/target/release/libtinyasr.so /app/vendor/tinyasr/lib/libtinyasr.so
RUN mkdir -p /app/vendor/tinyasr/models \
    && for name in en-es-it-pt.tzf hi-mr-ur.tzf silero_vad.onnx tinylid.bin tinypar.tpar; do \
         curl -fsSL "https://huggingface.co/TelegramMessenger/TinyASR/resolve/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/models/${name}.gz" -o "/tmp/${name}.gz" \
         && gzip -dc "/tmp/${name}.gz" > "/app/vendor/tinyasr/models/${name}" \
         && rm -f "/tmp/${name}.gz"; \
       done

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
