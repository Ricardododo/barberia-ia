# Etapa 1: dependencias y código de la app
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations

RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 barberia \
    && chown -R barberia:barberia /app
USER barberia

EXPOSE 8000

# Migra al arrancar (idempotente) y sirve la app con un solo worker: el chat,
# el dedupe de WhatsApp y el planificador de recordatorios viven en memoria.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
