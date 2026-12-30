# syntax=docker/dockerfile:1
# Zivo production image: on-device TinyASR speech recognition + on-device
# NeuTTS Mini 1 speech synthesis (browser WebAssembly + server batch/fallback)
# and cloud LLM through Pi harness.
# Multi-stage build: the final runtime carries only runtime packages, the
# prebuilt Python venv, production Node modules, the TinyASR shared library and
# model packs, and the application source.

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

# Download the pinned TinyASR INT4 language packs (and optional NeuTTS Mini 1
# weights when scripts/setup_neutts.sh plus a HF_TOKEN BuildKit secret are
# provided) in an isolated disposable stage.
FROM debian:bookworm-slim AS model-assets
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gzip mawk \
    && rm -rf /var/lib/apt/lists/*
ARG TINYASR_MODEL_REV=0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239
COPY requirements.txt /tmp/zivo-requirements.txt
COPY scripts /tmp/zivo-scripts
WORKDIR /out
RUN --mount=type=secret,id=HF_TOKEN,required=false \
    mkdir -p /out/tinyasr/models /out/neutts/models \
    && for name in en-es-it-pt.tzf hi-mr-ur.tzf silero_vad.onnx tinylid.bin tinypar.tpar; do \
         curl -fsSL "https://huggingface.co/TelegramMessenger/TinyASR/resolve/${TINYASR_MODEL_REV}/models/${name}.gz" -o "/tmp/${name}.gz" \
         && gzip -dc "/tmp/${name}.gz" > "/out/tinyasr/models/${name}" \
         && rm -f "/tmp/${name}.gz"; \
       done \
    && if [ -f /tmp/zivo-scripts/setup_neutts.sh ] && grep -q '^neutts' /tmp/zivo-requirements.txt; then \
         token="$(cat /run/secrets/HF_TOKEN 2>/dev/null || true)"; \
         if [ -n "$token" ]; then \
           HF_TOKEN="$token" sh /tmp/zivo-scripts/setup_neutts.sh /out/neutts/models; \
         else \
           echo "NeuTTS weights skipped: pass a HF_TOKEN BuildKit secret to enable on-device TTS"; \
         fi; \
       fi

# Build the Python virtualenv in its own disposable stage. The final image only
# receives /app/.venv, without pip, wheel, caches or build intermediates.
FROM node:22-bookworm-slim AS python-builder
ENV PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-venv python3-pip ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt ./
RUN python3 -m venv /app/.venv \
    && /app/.venv/bin/python -m pip install --no-cache-dir --upgrade pip wheel \
    && /app/.venv/bin/python -m pip install --no-cache-dir -r requirements.txt \
    && rm -rf /app/.venv/lib/python*/site-packages/pip \
             /app/.venv/lib/python*/site-packages/pip-*.dist-info \
             /app/.venv/lib/python*/site-packages/wheel \
             /app/.venv/lib/python*/site-packages/wheel-*.dist-info \
             /app/.venv/bin/pip /app/.venv/bin/pip3 /app/.venv/bin/pip3.* \
             /app/.venv/bin/wheel \
    && find /app/.venv -type d -name '__pycache__' -prune -exec rm -rf {} + \
    && find /app/.venv -type f -name '*.py[co]' -delete

# Install only the production Pi harness Node dependencies in a disposable
# stage. npm itself is not copied into the final image.
FROM node:22-bookworm-slim AS node-builder
WORKDIR /app/harness
COPY harness/package.json harness/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund --omit=dev

FROM node:22-bookworm-slim AS runtime
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    ZIVO_PYTHON=/app/.venv/bin/python \
    ZIVO_CHROME=/usr/bin/chromium \
    HOME=/data \
    XDG_CACHE_HOME=/data/.cache \
    ZIVO_BACKUP_DIR=/data/backups \
    ZIVO_HOST=0.0.0.0 \
    PORT=8787

RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 ca-certificates curl git tzdata util-linux passwd \
      ffmpeg tesseract-ocr tesseract-ocr-eng poppler-utils \
      libsndfile1 chromium fonts-dejavu-core fonts-liberation \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/* /root/.cache \
    && groupadd --system --gid 10001 zivo \
    && useradd --system --uid 10001 --gid zivo --home-dir /data --shell /usr/sbin/nologin zivo \
    && mkdir -p /app/harness/work /app/harness/agent /data/backups /data/.cache \
    && rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack /usr/local/include/node \
    && chown -R zivo:zivo /app/harness/work /app/harness/agent /data

WORKDIR /app

COPY . .
COPY --from=python-builder /app/.venv /app/.venv
COPY --from=node-builder /app/harness/node_modules /app/harness/node_modules
COPY --from=tinyasr-builder /build/src/target/release/libtinyasr.so /app/vendor/tinyasr/lib/libtinyasr.so
COPY --from=tinyasr-builder /build/src/web/tinyasr.wasm /build/src/web/tinyasr-relaxed.wasm /app/vendor/tinyasr/web/
COPY --from=model-assets /out/tinyasr/models /app/vendor/tinyasr/models
COPY --from=model-assets /out/neutts/models /app/vendor/neutts/models

RUN chmod -R a+rX /app \
    && chown -R zivo:zivo /app/harness/work /app/harness/agent /data \
    && chmod +x /app/deploy/docker-entrypoint.sh \
    && find /app/scripts -maxdepth 1 -name '*.sh' -exec chmod +x {} +

EXPOSE 8787
HEALTHCHECK --interval=15s --timeout=8s --start-period=25s --retries=5 \
  CMD curl -fsS http://127.0.0.1:8787/api/ready >/dev/null || exit 1
ENTRYPOINT ["/app/deploy/docker-entrypoint.sh"]
CMD ["/app/.venv/bin/python", "/app/tutor_app.py"]
