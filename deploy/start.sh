#!/bin/sh
set -eu

PORT_LISTEN="${PORT:-8080}"

# 1. Hornear/refrescar archivos raíz (ads.txt, meta AdSense, verificación Impact)
python -c "from services.monetization import bootstrap_archivos_raiz_y_meta; bootstrap_archivos_raiz_y_meta()" || true

# 2. Preparar configuración Nginx ejecutable por usuario no-root (stocklab)
mkdir -p /tmp/nginx_body /tmp/nginx_proxy /tmp/nginx_fastcgi /tmp/nginx_uwsgi /tmp/nginx_scgi
sed "s/__PORT__/${PORT_LISTEN}/g" /app/deploy/nginx.conf.template > /tmp/nginx.conf
nginx -t -e /tmp/nginx_error.log -c /tmp/nginx.conf

# 3. Arrancar Streamlit en segundo plano bajo /terminal en puerto interno 8502
streamlit run /app/app.py \
  --server.address=127.0.0.1 \
  --server.port=8502 \
  --server.baseUrlPath=terminal \
  --server.headless=true \
  --server.enableWebsocketCompression=true &
ST_PID=$!

# 4. Esperar a que Streamlit responda healthy (máx. 40s) antes de abrir tráfico en Nginx
i=0
while [ "$i" -lt 80 ]; do
  if ! kill -0 "$ST_PID" 2>/dev/null; then
    echo "[ERROR] Streamlit terminó inesperadamente durante el arranque." >&2
    exit 1
  fi
  if curl -fsS "http://127.0.0.1:8502/terminal/_stcore/health" >/dev/null 2>&1; then
    break
  fi
  i=$((i + 1))
  sleep 0.5
done

# 5. Arrancar Nginx (sin requerir permisos root en /var/log/nginx) y vigilar ambos procesos
nginx -e /tmp/nginx_error.log -c /tmp/nginx.conf -g "daemon off;" &
NGX_PID=$!

trap 'kill -TERM "$ST_PID" "$NGX_PID" 2>/dev/null || true' INT TERM

while kill -0 "$ST_PID" 2>/dev/null && kill -0 "$NGX_PID" 2>/dev/null; do
  sleep 2
done

echo "[WARN] Uno de los procesos (Streamlit/Nginx) finalizó; cerrando contenedor." >&2
if [ -f /tmp/nginx_error.log ]; then
  cat /tmp/nginx_error.log >&2 || true
fi
kill -TERM "$ST_PID" "$NGX_PID" 2>/dev/null || true
wait || true
exit 1
