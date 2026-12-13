#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
#  VHM (:8767) & Vpanel (:8766) — One-Line Linux VPS Installer
#  Usage:
#    curl -fsSL https://raw.githubusercontent.com/heshamsaadh05/vpanel/main/install.sh | bash
# ==============================================================================

if [[ "${EUID}" -ne 0 ]]; then
  echo "[ERROR] Please run this installer as root (e.g. sudo bash)." >&2
  exit 1
fi

REPO_URL="${VPANEL_REPO:-https://github.com/heshamsaadh05/vpanel.git}"
BRANCH="${VPANEL_BRANCH:-main}"
INSTALL_DIR="${VPANEL_DIR:-/opt/vpanel}"

echo ""
echo "=============================================================="
echo "  Installing VHM (:8767) & Vpanel (:8766) Hosting Stack"
echo "  Repository : ${REPO_URL} (${BRANCH})"
echo "  Target Dir : ${INSTALL_DIR}"
echo "=============================================================="
echo ""

echo "[1/6] Installing system packages (Nginx, MariaDB, PHP, Python3, Git)..."
if command -v dnf >/dev/null 2>&1; then
  dnf install -y epel-release || true
  dnf install -y git curl unzip tar nginx mariadb-server mariadb \
    php-fpm php-cli php-pdo php-mysqlnd php-mbstring php-xml php-bcmath php-curl php-zip \
    python3 python3-pip || \
  dnf install -y git curl unzip tar nginx mariadb-server mariadb \
    php-fpm php-cli php-pdo php-mysqlnd php-mbstring php-xml php-curl \
    python3 python3-pip
  dnf install -y certbot python3-certbot-nginx || true
  FPM_SERVICE="php-fpm.service"
  FPM_DIR="/etc/php-fpm.d"
  PHP_INI_DIR="/etc/php.d"
elif command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y git curl unzip tar nginx mariadb-server mariadb-client \
    php-fpm php-cli php-mysql php-mbstring php-xml php-bcmath php-curl php-zip \
    python3 python3-venv python3-pip certbot python3-certbot-nginx
  FPM_SERVICE="$(systemctl list-unit-files 'php*-fpm.service' --no-legend | awk '{print $1}' | head -n1 || echo 'php-fpm.service')"
  FPM_DIR="$(find /etc/php -type d -name pool.d 2>/dev/null | head -n1 || echo '/etc/php-fpm.d')"
  PHP_INI_DIR="$(find /etc/php -type d -path '*/fpm/conf.d' 2>/dev/null | head -n1 || echo '/etc/php.d')"
else
  echo "[ERROR] Unsupported Linux distribution (requires dnf or apt-get)." >&2
  exit 1
fi

echo "[2/6] Configuring Composer, PHP upload limits, and core services..."
if ! command -v composer >/dev/null 2>&1; then
  curl -sS https://getcomposer.org/installer | php -- --install-dir=/usr/local/bin --filename=composer || true
fi

mkdir -p /etc/vpanel/ssl /run/php-fpm "${PHP_INI_DIR}"
cat > "${PHP_INI_DIR}/99-vpanel-uploads.ini" <<'EOF'
upload_max_filesize = 100M
post_max_size = 105M
max_execution_time = 120
memory_limit = 256M
EOF

systemctl enable --now mariadb
systemctl enable --now "${FPM_SERVICE}"
systemctl enable --now nginx

echo "[3/6] Downloading VHM & Vpanel from GitHub..."
if [[ -d "${INSTALL_DIR}/.git" ]]; then
  git -C "${INSTALL_DIR}" fetch origin "${BRANCH}"
  git -C "${INSTALL_DIR}" checkout "${BRANCH}"
  git -C "${INSTALL_DIR}" pull --ff-only origin "${BRANCH}"
else
  if [[ -d "${INSTALL_DIR}" && -d "${INSTALL_DIR}/state" ]]; then
    echo "Preserving existing state directory..."
    TMP_CLONE="$(mktemp -d)"
    git clone --branch "${BRANCH}" --depth 1 "${REPO_URL}" "${TMP_CLONE}"
    cp -a "${TMP_CLONE}/." "${INSTALL_DIR}/"
    rm -rf "${TMP_CLONE}"
  else
    rm -rf "${INSTALL_DIR}"
    git clone --branch "${BRANCH}" --depth 1 "${REPO_URL}" "${INSTALL_DIR}"
  fi
fi

echo "[4/6] Setting up Python virtual environment and dependencies..."
python3 -m venv "${INSTALL_DIR}/.venv"
"${INSTALL_DIR}/.venv/bin/pip" install --upgrade pip -q
"${INSTALL_DIR}/.venv/bin/pip" install -r "${INSTALL_DIR}/requirements.txt" -q

echo "[5/6] Configuring systemd services (vpanel :8766 & vhm :8767)..."
cat > /etc/systemd/system/vpanel.service <<EOF
[Unit]
Description=Vpanel Hosting Control Panel (:8766)
After=network.target nginx.service mariadb.service

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
Environment=MADAR_CONSOLE_MODE=vpanel
Environment=MADAR_EXECUTION_MODE=linux
Environment=MADAR_STATE=${INSTALL_DIR}/state
Environment=MADAR_FPM_SERVICE=${FPM_SERVICE}
Environment=MADAR_FPM_DIR=${FPM_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/python -m uvicorn panel.app:app --host 0.0.0.0 --port 8766
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/vhm.service <<EOF
[Unit]
Description=VHM Server Administration Panel (:8767)
After=network.target nginx.service mariadb.service

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
Environment=MADAR_CONSOLE_MODE=vhm
Environment=MADAR_EXECUTION_MODE=linux
Environment=MADAR_STATE=${INSTALL_DIR}/state
Environment=MADAR_FPM_SERVICE=${FPM_SERVICE}
Environment=MADAR_FPM_DIR=${FPM_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/python -m uvicorn panel.app:app --host 0.0.0.0 --port 8767
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

# Open firewall ports if firewalld or ufw is active
if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
  firewall-cmd --permanent --add-service=http || true
  firewall-cmd --permanent --add-service=https || true
  firewall-cmd --permanent --add-port=8766/tcp || true
  firewall-cmd --permanent --add-port=8767/tcp || true
  firewall-cmd --reload || true
elif command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp || true
  ufw allow 443/tcp || true
  ufw allow 8766/tcp || true
  ufw allow 8767/tcp || true
fi

echo "[6/6] Starting VHM & Vpanel services..."
systemctl daemon-reload
systemctl enable --now vpanel.service vhm.service
systemctl restart vpanel.service vhm.service
sleep 2

SERVER_IP="$(curl -4 -fsS --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')"

echo ""
echo "=============================================================="
echo "  VHM & Vpanel Installed Successfully!"
echo "=============================================================="
echo "  VHM   (Server Admin) : http://${SERVER_IP}:8767"
echo "    -> Username        : root"
echo "    -> Password        : <Your Linux Server Root Password>"
echo ""
echo "  Vpanel (Accounts)    : http://${SERVER_IP}:8766"
echo "    -> Login with any hosting account username & password"
echo "       created in VHM (or instant SSO from List Accounts)."
echo ""
echo "  Services Status:"
echo "    nginx   : $(systemctl is-active nginx || true)"
echo "    mariadb : $(systemctl is-active mariadb || true)"
echo "    php-fpm : $(systemctl is-active "${FPM_SERVICE}" || true)"
echo "    vhm     : $(systemctl is-active vhm || true)"
echo "    vpanel  : $(systemctl is-active vpanel || true)"
echo "=============================================================="
echo ""
