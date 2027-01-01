# syntax=docker/dockerfile:1
# ── Stage 1: dependency builder ──────────────────────────────────────────────
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install -r requirements.txt


# ── Stage 2: minimal, non-root, OpenShift-compatible runtime ─────────────────
FROM python:3.12-slim AS runtime

LABEL org.opencontainers.image.title="Platform Operations Dashboard" \
      org.opencontainers.image.description="Kubernetes/OpenShift MCP fleet health, adoption analytics, and SRE alerting control plane" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    APP_HOST=0.0.0.0 \
    APP_PORT=9200 \
    LOG_FORMAT=json

WORKDIR /app

# UID 10001 with GID 0 (root group) satisfies both Kubernetes runAsNonRoot
# and OpenShift restricted-v2 arbitrary-UID SecurityContextConstraints.
RUN useradd --uid 10001 --gid 0 --no-create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/data

COPY --from=builder /opt/venv /opt/venv
COPY app ./app
COPY static ./static
COPY templates ./templates

RUN chgrp -R 0 /app && chmod -R g=u /app/data && chown -R 10001:0 /app/data

USER 10001:0

EXPOSE 9200

# Stdlib probe avoids shipping curl/libcurl in the runtime image
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=15s \
    CMD ["python", "-c", "import os, urllib.request; port = os.environ.get('APP_PORT', '9200'); urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz', timeout=4)"]

CMD ["python", "-m", "app.main"]
