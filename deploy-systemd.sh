#!/bin/bash
# Alternative: Deploy without Docker using systemd on RHEL / Ubuntu
# Prerequisites: Python 3.11+, PostgreSQL (optional), Redis (optional)

set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-/opt/platform-ops-dashboard}"
VENV_DIR="${DEPLOY_DIR}/venv"
SERVICE_NAME="platform-ops-dashboard"
SERVICE_USER="${SERVICE_USER:-platformops}"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
APP_PORT="${APP_PORT:-9100}"

echo "=== Systemd deployment for Platform Operations Dashboard ==="

echo "[1/6] Ensuring dedicated non-root user (${SERVICE_USER})..."
if ! id -u "${SERVICE_USER}" >/dev/null 2>&1; then
    useradd --system --no-create-home --shell /sbin/nologin "${SERVICE_USER}"
fi
mkdir -p "${DEPLOY_DIR}/data"

echo "[2/6] Creating virtualenv..."
python3 -m venv "${VENV_DIR}"
source "${VENV_DIR}/bin/activate"

echo "[3/6] Installing dependencies..."
pip install --upgrade pip
pip install -r "${DEPLOY_DIR}/requirements.txt"

echo "[4/6] Setting up .env and permissions..."
if [ ! -f "${DEPLOY_DIR}/.env" ]; then
    cp "${DEPLOY_DIR}/.env.example" "${DEPLOY_DIR}/.env"
    echo "IMPORTANT: Edit ${DEPLOY_DIR}/.env with your credentials"
fi
chmod 600 "${DEPLOY_DIR}/.env"
chown -R "${SERVICE_USER}:${SERVICE_USER}" "${DEPLOY_DIR}"

echo "[5/6] Creating systemd service..."
cat > "${SERVICE_FILE}" << UNIT
[Unit]
Description=Platform Operations Dashboard
After=network.target postgresql.service
Wants=postgresql.service

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_USER}
WorkingDirectory=${DEPLOY_DIR}
EnvironmentFile=${DEPLOY_DIR}/.env
Environment=PATH=${VENV_DIR}/bin:/usr/local/bin:/usr/bin
ExecStart=${VENV_DIR}/bin/python -m app.main
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=${DEPLOY_DIR}/data
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
UNIT

echo "[6/6] Enabling and starting service..."
systemctl daemon-reload
systemctl enable "${SERVICE_NAME}"
systemctl restart "${SERVICE_NAME}"

echo ""
echo "=== Service status ==="
systemctl status "${SERVICE_NAME}" --no-pager || true
echo ""
echo "Dashboard: http://$(hostname):${APP_PORT}/"
echo "Logs:      journalctl -u ${SERVICE_NAME} -f"
