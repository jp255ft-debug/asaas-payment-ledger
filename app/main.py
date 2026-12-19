"""Aplicacao FastAPI do asaas-payment-ledger.

Rotas sao SEMPRE `def` (sincronas). O unico `async` do projeto e o `lifespan`,
exigido pelo proprio FastAPI para o startup; ele nao faz I/O assincrono.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

import app.models  # noqa: F401  registra as 4 tabelas em Base.metadata (create_all)
from app.api.routes_charges import ledger_router
from app.api.routes_charges import router as charges_router
from app.api.routes_webhooks import router as webhooks_router
from app.core.config import settings
from app.core.database import check_db, init_db

logging.basicConfig(
    level=settings.LOG_LEVEL,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Startup: cria as tabelas pendentes e registra a config sem segredos."""
    logger.info("iniciando asaas-payment-ledger: %s", settings.resumo_seguro())
    init_db()
    yield


app = FastAPI(title="asaas-payment-ledger", version="0.1.0", lifespan=lifespan)
app.include_router(charges_router)
app.include_router(ledger_router)
app.include_router(webhooks_router)


@app.get("/health")
def health() -> JSONResponse:
    """Healthcheck: 200 se o Postgres responder ao `SELECT 1`; 503 se nao."""
    if check_db():
        return JSONResponse(status_code=200, content={"status": "ok", "database": "connected"})
    return JSONResponse(
        status_code=503,
        content={"status": "error", "database": "disconnected"},
    )
