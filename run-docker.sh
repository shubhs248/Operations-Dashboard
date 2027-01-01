#!/bin/bash
# Build and run the Platform Operations Dashboard container standalone
# Optional env vars:
#   PORT=9200
#   DOCKER_NETWORK=bridge            (set to "host" only if connecting to host-bound PG/Redis)
#   POSTGRES_CONTAINER=              (optional existing Postgres container to provision DB in)
#   POSTGRES_ADMIN_USER=postgres
#   DASHBOARD_DB_PASSWORD=           (required when POSTGRES_CONTAINER is set)
#   HTTP_PROXY / HTTPS_PROXY / NO_PROXY

set -euo pipefail

IMAGE_NAME="platform-ops-dashboard"
CONTAINER_NAME="platform-ops-dashboard"
PORT="${PORT:-9200}"
DOCKER_NETWORK="${DOCKER_NETWORK:-bridge}"

echo "==> Stopping existing container (if any)..."
docker stop "${CONTAINER_NAME}" 2>/dev/null || true
docker rm "${CONTAINER_NAME}" 2>/dev/null || true

BUILD_ARGS=()
if [[ -n "${HTTP_PROXY:-}" ]]; then
  BUILD_ARGS+=(--build-arg "http_proxy=${HTTP_PROXY}")
fi
if [[ -n "${HTTPS_PROXY:-}" ]]; then
  BUILD_ARGS+=(--build-arg "https_proxy=${HTTPS_PROXY}")
fi
if [[ -n "${NO_PROXY:-}" ]]; then
  BUILD_ARGS+=(--build-arg "no_proxy=${NO_PROXY}")
fi

echo "==> Building image..."
docker build "${BUILD_ARGS[@]}" -t "${IMAGE_NAME}" .

EXTRA_ENV=()
if [[ -n "${POSTGRES_CONTAINER:-}" ]]; then
  if [[ -z "${DASHBOARD_DB_PASSWORD:-}" ]]; then
    echo "ERROR: Set DASHBOARD_DB_PASSWORD when provisioning via POSTGRES_CONTAINER." >&2
    exit 1
  fi
  PG_ADMIN="${POSTGRES_ADMIN_USER:-postgres}"
  echo "==> Ensuring DB user and database exist (idempotent)..."
  docker exec "${POSTGRES_CONTAINER}" psql -U "${PG_ADMIN}" -tc \
    "SELECT 1 FROM pg_roles WHERE rolname='dashboard'" | grep -q 1 || \
    docker exec "${POSTGRES_CONTAINER}" psql -U "${PG_ADMIN}" -c \
    "CREATE USER dashboard WITH PASSWORD '${DASHBOARD_DB_PASSWORD}';"

  docker exec "${POSTGRES_CONTAINER}" psql -U "${PG_ADMIN}" -tc \
    "SELECT 1 FROM pg_database WHERE datname='platform_ops_dashboard'" | grep -q 1 || \
    docker exec "${POSTGRES_CONTAINER}" psql -U "${PG_ADMIN}" -c \
    "CREATE DATABASE platform_ops_dashboard OWNER dashboard;"

  EXTRA_ENV+=(-e "DATABASE_URL=postgresql://dashboard:${DASHBOARD_DB_PASSWORD}@localhost:5432/platform_ops_dashboard")
fi

PORT_ARGS=()
if [[ "${DOCKER_NETWORK}" != "host" ]]; then
  PORT_ARGS=(-p "${PORT}:${PORT}")
fi

echo "==> Starting container (network=${DOCKER_NETWORK})..."
docker run -d \
  --name "${CONTAINER_NAME}" \
  --network "${DOCKER_NETWORK}" \
  "${PORT_ARGS[@]}" \
  -v platform-ops-data:/app/data \
  --env-file .env \
  -e "APP_PORT=${PORT}" \
  -e "APP_HOST=0.0.0.0" \
  "${EXTRA_ENV[@]}" \
  --restart unless-stopped \
  "${IMAGE_NAME}"

echo ""
echo "==> Dashboard running at http://$(hostname):${PORT}"
echo "==> Logs: docker logs -f ${CONTAINER_NAME}"
