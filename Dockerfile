# StockLab · Imagen de producción (compatible con ARM64 Oracle Ampere y AMD64)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Europe/Madrid

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Instalar dependencias primero para aprovechar caché de capas Docker
COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt

# Copiar código de la aplicación
COPY . /app

# Usuario sin privilegios con permisos de escritura en /app (SQLite caché y data_cache)
RUN useradd -m -u 1000 stocklab \
    && mkdir -p /app/data_cache \
    && chown -R stocklab:stocklab /app

USER stocklab

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=8s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8501/_stcore/health || exit 1

CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
