#!/usr/bin/env bash
set -euo pipefail

# VHM (:8767) + Vpanel (:8766) Core Linux Production Installer
# Stack: Nginx + PHP-FPM + MariaDB + Certbot (Let's Encrypt) + Python FastAPI Control Plane
# Supports: Ubuntu 22.04/24.04, Debian 12, AlmaLinux/Rocky 9

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this installer as root." >&2
  exit 1
fi

INSTALL_DIR="${VPANEL_DIR:-/opt/vpanel}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[1/5] Installing core hosting packages (Nginx, MariaDB, PHP-FPM, Certbot, Python3)..."
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y nginx mariadb-server php-fpm php-mysql php-curl php-mbstring php-xml php-zip certbot python3-certbot-nginx python3 python3-venv python3-pip quota
  FPM_SERVICE="$(systemctl list-unit-files 'php*-fpm.service' --no-legend | awk '{print $1}' | head -n1 || echo 'php-fpm.service')"
  FPM_DIR="$(find /etc/php -type d -name pool.d 2>/dev/null | head -n1 || echo '/etc/php-fpm.d')"
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y epel-release || true
  dnf install -y nginx mariadb-server php-fpm php-mysqlnd php-mbstring php-xml php-json certbot python3-certbot-nginx python3 python3-pip quota
  FPM_SERVICE="php-fpm.service"
  FPM_DIR="/etc/php-fpm.d"
else
  echo "Unsupported Linux distribution (requires apt-get or dnf)." >&2
  exit 1
fi

echo "[2/5] Enabling core services..."
mkdir -p /etc/vpanel/ssl /run/php-fpm
systemctl enable --now nginx mariadb "${FPM_SERVICE}"

echo "[3/5] Deploying Vpanel & VHM application into ${INSTALL_DIR}..."
mkdir -p "${INSTALL_DIR}"
if [[ "${SCRIPT_DIR}" != "${INSTALL_DIR}" ]]; then
  cp -a "${SCRIPT_DIR}/." "${INSTALL_DIR}/"
fi
python3 -m venv "${INSTALL_DIR}/.venv"
"${INSTALL_DIR}/.venv/bin/pip" install --upgrade pip
"${INSTALL_DIR}/.venv/bin/pip" install -r "${INSTALL_DIR}/requirements.txt"

echo "[4/5] Installing systemd services (vpanel :8766 & vhm :8767)..."
cat >/etc/systemd/system/vpanel.service <<EOF
[Unit]
Description=Vpanel Hosting Control Panel (:8766)
After=network.target nginx.service mariadb.service

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
Environment=MADAR_CONSOLE_MODE=vpanel
Environment=MADAR_EXECUTION_MODE=linux
Environment=MADAR_FPM_SERVICE=${FPM_SERVICE}
Environment=MADAR_FPM_DIR=${FPM_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/python -m uvicorn panel.app:app --host 0.0.0.0 --port 8766
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat >/etc/systemd/system/vhm.service <<EOF
[Unit]
Description=VHM Server Management Panel (:8767)
After=network.target nginx.service mariadb.service

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
Environment=MADAR_CONSOLE_MODE=vhm
Environment=MADAR_EXECUTION_MODE=linux
Environment=MADAR_FPM_SERVICE=${FPM_SERVICE}
Environment=MADAR_FPM_DIR=${FPM_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/python -m uvicorn panel.app:app --host 0.0.0.0 --port 8767
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

echo "[5/5] Starting Vpanel & VHM services..."
systemctl daemon-reload
systemctl enable --now vpanel.service vhm.service

SERVER_IP="$(hostname -I | awk '{print $1}')"
echo ""
echo "=========================================================="
echo " VHM & Vpanel Core Linux Stack Installed Successfully!"
echo " VHM   (Server Admin) : http://${SERVER_IP}:8767"
echo " Vpanel (Hosting)     : http://${SERVER_IP}:8766"
echo " Credentials File     : ${INSTALL_DIR}/state/bootstrap.json"
echo "=========================================================="
