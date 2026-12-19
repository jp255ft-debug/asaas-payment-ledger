# Imagem da API (asaas-payment-ledger) — Python 3.12 sincrono, sem segredos embutidos.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Copiamos o pacote antes do `pip install .` porque o setuptools precisa achar `app*`.
# `tests` entra na imagem (Fase 7) para `make test` rodar a suite via `docker compose exec`.
COPY pyproject.toml ./
COPY app ./app
COPY scripts ./scripts
COPY tests ./tests

# `.[dev]` instala pytest + respx + ruff (extras declarados no pyproject.toml).
RUN pip install --no-cache-dir ".[dev]"

# Usuario sem privilegios.
RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
