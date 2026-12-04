#!/usr/bin/env bash
# ==============================================================================
# StockLab · Instalador automático para Oracle Cloud Always Free (Ubuntu 22/24)
# ==============================================================================
# Compatible con Oracle Ampere A1 (ARM64) y AMD/Intel (x86_64).
# Ejecutar como usuario ubuntu con sudo:
#   curl -fsSL https://raw.githubusercontent.com/rubenda340-lang/stock-lab/main/deploy/setup_oracle.sh | sudo bash
# ==============================================================================

set -euo pipefail

REPO_URL="${STOCKLAB_REPO_URL:-https://github.com/rubenda340-lang/stock-lab.git}"
INSTALL_DIR="${STOCKLAB_DIR:-/opt/stock-lab}"
REAL_USER="${SUDO_USER:-$USER}"

echo "================================================================"
echo " StockLab · Configuración de servidor Oracle Cloud Always Free"
echo "================================================================"

if [ "$(id -u)" -ne 0 ]; then
  echo "[ERROR] Ejecuta este script con sudo (ej: sudo bash setup_oracle.sh)."
  exit 1
fi

echo "[1/5] Actualizando paquetes base..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl git iptables-persistent netfilter-persistent

echo "[2/5] Instalando Docker Engine y Docker Compose..."
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker
if id "$REAL_USER" >/dev/null 2>&1; then
  usermod -aG docker "$REAL_USER" || true
fi

echo "[3/5] Abriendo puertos 80 y 443 en firewall local (iptables Oracle Ubuntu)..."
# Las imágenes Ubuntu de Oracle bloquean 80/443 en iptables por defecto incluso
# después de abrir la Security List en la consola web de Oracle.
_open_port() {
  local proto="$1"
  local port="$2"
  if ! iptables -C INPUT -p "$proto" --dport "$port" -j ACCEPT 2>/dev/null; then
    iptables -I INPUT 1 -m state --state NEW -p "$proto" --dport "$port" -j ACCEPT
  fi
}
_open_port tcp 80
_open_port tcp 443
_open_port udp 443
netfilter-persistent save >/dev/null 2>&1 || true

echo "[4/5] Configurando memoria swap de seguridad (2 GB si no existe)..."
if ! swapon --show | grep -q '/swapfile'; then
  fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  if ! grep -q '^/swapfile ' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
fi

echo "[5/5] Descargando StockLab en ${INSTALL_DIR}..."
if [ -d "${INSTALL_DIR}/.git" ]; then
  git -C "$INSTALL_DIR" pull --ff-only
else
  git clone "$REPO_URL" "$INSTALL_DIR"
fi

if [ ! -f "${INSTALL_DIR}/.env" ] && [ -f "${INSTALL_DIR}/.env.example" ]; then
  cp "${INSTALL_DIR}/.env.example" "${INSTALL_DIR}/.env"
  chmod 600 "${INSTALL_DIR}/.env"
fi

chmod +x "${INSTALL_DIR}/deploy/setup_oracle.sh" "${INSTALL_DIR}/deploy/actualizar.sh" 2>/dev/null || true
if id "$REAL_USER" >/dev/null 2>&1; then
  chown -R "${REAL_USER}:${REAL_USER}" "$INSTALL_DIR"
fi

echo ""
echo "================================================================"
echo " [OK] Servidor preparado correctamente."
echo "================================================================"
echo ""
echo "Siguientes pasos:"
echo "  1. Edita las claves y el dominio en:  nano ${INSTALL_DIR}/.env"
echo "     (Recuerda rellenar STOCKLAB_DOMAIN y APP_PUBLIC_URL)"
echo "  2. Arranca StockLab 24/7 con HTTPS:"
echo "     cd ${INSTALL_DIR} && sudo docker compose up -d --build"
echo "  3. Ver logs en directo:"
echo "     cd ${INSTALL_DIR} && sudo docker compose logs -f"
echo ""
