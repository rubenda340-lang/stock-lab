# StockLab · Imagen de producción (Google Cloud Run / Docker / VPS)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Europe/Madrid \
    PORT=8080

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    nginx \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Instalar dependencias primero para aprovechar caché de capas Docker
COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt

# Copiar código de la aplicación, normalizar saltos LF de scripts, hornear archivos raíz y precompilar bytecode
COPY . /app
RUN sed -i 's/\r$//' /app/deploy/start.sh /app/deploy/nginx.conf.template \
    && chmod +x /app/deploy/start.sh \
    && python -c "from services.monetization import bootstrap_archivos_raiz_y_meta; bootstrap_archivos_raiz_y_meta()" \
    && python -m compileall -q app.py market_data.py views services database components utils

# Usuario sin privilegios con permisos de escritura en /app, static raíz de Streamlit y directorios Nginx
RUN useradd -m -u 1000 stocklab \
    && mkdir -p /app/data_cache /var/log/nginx /var/lib/nginx \
    && chown -R stocklab:stocklab /app /var/log/nginx /var/lib/nginx \
    && ST_STATIC_DIR="$(python -c 'import os, streamlit; print(os.path.join(os.path.dirname(streamlit.__file__), "static"))')" \
    && chown -R stocklab:stocklab "$ST_STATIC_DIR"

USER stocklab

# Validar la configuración Nginx exactamente como usuario no-root durante el build
RUN mkdir -p /tmp/nginx_body /tmp/nginx_proxy /tmp/nginx_fastcgi /tmp/nginx_uwsgi /tmp/nginx_scgi \
    && sed 's/__PORT__/8080/g' /app/deploy/nginx.conf.template > /tmp/nginx_build_test.conf \
    && nginx -t -e /tmp/nginx_build_err.log -c /tmp/nginx_build_test.conf \
    && rm -f /tmp/nginx_build_test.conf /tmp/nginx_build_err.log

EXPOSE 8080 8501

HEALTHCHECK --interval=30s --timeout=8s --start-period=45s --retries=3 \
    CMD sh -c 'curl -fsS "http://127.0.0.1:${PORT:-8080}/_stcore/health" || exit 1'

CMD ["/app/deploy/start.sh"]
