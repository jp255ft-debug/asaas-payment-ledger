"""Engine SQLAlchemy 2.x SINCRONO (psycopg v3), sessao e checagem de conexao.

Nada de `async`/`asyncpg` aqui: o projeto inteiro e sincrono por regra.
As 4 tabelas (`charges`, `webhook_events`, `ledger_entries`, `reconciliation_logs`)
sao definidas na Fase 3 em `app/models/tables.py` e herdam de `Base`.
"""

import logging
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Base declarativa das tabelas do projeto."""


# `create_engine` nao abre conexao na importacao; a conexao e sob demanda.
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Dependency do FastAPI: entrega uma Session e fecha ao final da requisicao."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Atalho de tipagem para as rotas (Fase 4 em diante).
SessionDep = Annotated[Session, Depends(get_db)]


def init_db() -> None:
    """Cria as tabelas que ainda nao existem (V1 sem Alembic, por regra).

    Tambem garante, de forma idempotente, o indice unico parcial do ledger
    (`uq_ledger_charge_entry_account`) em bancos cuja tabela ja existia antes da Fase 6.
    """
    from app.models.tables import LEDGER_SINGLE_CYCLE_WHERE

    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_ledger_charge_entry_account "
                "ON ledger_entries (charge_id, entry_type, account) "
                f"WHERE {LEDGER_SINGLE_CYCLE_WHERE}"
            )
        )
    logger.info("init_db concluido; tabelas conhecidas: %s", sorted(Base.metadata.tables))


def check_db() -> bool:
    """Executa `SELECT 1`; devolve True se o banco respondeu, False caso contrario.

    Nunca registra a excecao completa para nao vazar URL/credenciais em log.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError as exc:
        logger.warning("Banco inacessivel (%s)", type(exc).__name__)
        return False
