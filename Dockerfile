# StockLab · Imagen de producción (Google Cloud Run / Docker / VPS)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Europe/Madrid \
    PORT=8501

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Instalar dependencias primero para aprovechar caché de capas Docker
COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt

# Copiar código de la aplicación, hornear archivos raíz (ads.txt/robots.txt/sitemap.xml + meta AdSense) y precompilar bytecode
COPY . /app
RUN python -c "from services.monetization import bootstrap_archivos_raiz_y_meta; bootstrap_archivos_raiz_y_meta()" \
    && python -m compileall -q app.py market_data.py views services database components utils

# Usuario sin privilegios con permisos de escritura en /app y static raíz de Streamlit (ads.txt/robots.txt)
RUN useradd -m -u 1000 stocklab \
    && mkdir -p /app/data_cache \
    && chown -R stocklab:stocklab /app \
    && ST_STATIC_DIR="$(python -c 'import os, streamlit; print(os.path.join(os.path.dirname(streamlit.__file__), "static"))')" \
    && chown -R stocklab:stocklab "$ST_STATIC_DIR"

USER stocklab

EXPOSE 8080 8501

HEALTHCHECK --interval=30s --timeout=8s --start-period=40s --retries=3 \
    CMD sh -c 'curl -fsS "http://127.0.0.1:${PORT:-8501}/_stcore/health" || exit 1'

CMD ["sh", "-c", "python -c 'from services.monetization import bootstrap_archivos_raiz_y_meta; bootstrap_archivos_raiz_y_meta()' || true; exec streamlit run app.py --server.address=0.0.0.0 --server.port=${PORT:-8501} --server.headless=true --server.enableWebsocketCompression=true"]
