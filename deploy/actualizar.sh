#!/usr/bin/env bash
# Actualiza StockLab en Oracle Cloud desde main y reconstruye sin perder certificados SSL.
set -euo pipefail

cd "$(dirname "$0")/.."
echo "[1/3] Descargando últimos cambios de GitHub (main)..."
git pull --ff-only origin main

echo "[2/3] Reconstruyendo y reiniciando contenedor StockLab..."
docker compose up -d --build stocklab

echo "[3/3] Estado de los servicios:"
docker compose ps
