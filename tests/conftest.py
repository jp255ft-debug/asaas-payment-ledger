"""Fixtures da suite de testes (Fase 7): isolamento total e deterministico.

Regras atendidas (`.clinerules/01-project-rules.md`):
- Nenhum teste chama `api-sandbox.asaas.com` de verdade: `respx` intercepta o
  `httpx` e so deixa passar o `TestClient` (host `testserver`); qualquer outro
  request sem mock explicito falha na hora.
- O banco usado e SEMPRE `asaas_ledger_test` (derivado ou validado por
  `TEST_DATABASE_URL`); o banco de desenvolvimento nunca e tocado.
- `TestClient(app)` e criado SEM `with` de proposito: o lifespan (que roda
  `init_db()` no engine global de desenvolvimento) nao e disparado.
- Nenhum `float` toca dinheiro nos testes: JSONs com valores monetarios usam
  `Decimal` serializado como numero literal por `json_com_decimais`.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401  registra as 4 tabelas em Base.metadata
from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from factories import TOKEN_WEBHOOK, json_com_decimais

NOME_BANCO_TESTE = "asaas_ledger_test"
TRUNCATE_SQL = (
    "TRUNCATE TABLE ledger_entries, webhook_events, reconciliation_logs, charges "
    "RESTART IDENTITY CASCADE"
)


def _url_do_banco_de_teste() -> str:
    """Resolve a URL do banco de teste; guarda-civil contra o banco de desenvolvimento.

    `TEST_DATABASE_URL` so e aceito quando aponta para a MESMA instancia (host/porta)
    do `DATABASE_URL` efetivo do processo e para o banco `asaas_ledger_test`. Dentro do
    container o `.env` chega com `localhost:5434` (inacessivel), entao a URL e derivada
    do `DATABASE_URL` do processo trocando apenas o nome do banco.
    """
    base = make_url(settings.DATABASE_URL)
    candidata = os.environ.get("TEST_DATABASE_URL")
    if candidata:
        alvo = make_url(candidata)
        mesma_instancia = (alvo.host, alvo.port) == (base.host, base.port)
        if mesma_instancia and alvo.database == NOME_BANCO_TESTE:
            return alvo.render_as_string(hide_password=False)
    derivada = base.set(database=NOME_BANCO_TESTE)
    if not (derivada.database or "").endswith("_test"):
        pytest.exit("banco de teste invalido: o nome precisa terminar em _test", returncode=2)
    return derivada.render_as_string(hide_password=False)


def _garantir_banco_de_teste() -> None:
    """Cria `asaas_ledger_test` se ainda nao existir (CREATE DATABASE exige AUTOCOMMIT)."""
    engine_base = create_engine(settings.DATABASE_URL, isolation_level="AUTOCOMMIT")
    try:
        with engine_base.connect() as conn:
            existe = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :nome"),
                {"nome": NOME_BANCO_TESTE},
            ).scalar_one_or_none()
            if existe is None:
                conn.execute(text(f'CREATE DATABASE "{NOME_BANCO_TESTE}"'))
    finally:
        engine_base.dispose()


@pytest.fixture(scope="session")
def engine_teste() -> Iterator[Engine]:
    """Banco `asaas_ledger_test`: criado se faltar; schema recriado por sessao."""
    _garantir_banco_de_teste()
    engine = create_engine(_url_do_banco_de_teste())
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def fabrica_sessoes(engine_teste: Engine) -> sessionmaker[Session]:
    """Fabrica de sessoes ligadas ao engine de teste."""
    return sessionmaker(bind=engine_teste, autoflush=False, expire_on_commit=False)


@pytest.fixture(autouse=True)
def _limpar_tabelas(engine_teste: Engine) -> Iterator[None]:
    """Zera as 4 tabelas antes de cada teste (isolamento total entre testes)."""
    with engine_teste.begin() as conn:
        conn.execute(text(TRUNCATE_SQL))
    yield


@pytest.fixture(autouse=True)
def http_falso() -> Iterator[respx.MockRouter]:
    """Bloqueia qualquer HTTP real; so o `TestClient` (host `testserver`) passa."""
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as router:
        router.route(host="testserver").pass_through()
        yield router


@pytest.fixture
def db_session(fabrica_sessoes: sessionmaker[Session]) -> Iterator[Session]:
    """Sessao de verificacao do teste (nunca a mesma usada pelas rotas)."""
    sessao = fabrica_sessoes()
    try:
        yield sessao
    finally:
        sessao.rollback()
        sessao.close()


@pytest.fixture
def client(fabrica_sessoes: sessionmaker[Session]) -> Iterator[TestClient]:
    """`TestClient` com `get_db` sobrescrito e SEM lifespan (nao roda `init_db`)."""

    def _get_db_teste() -> Iterator[Session]:
        sessao = fabrica_sessoes()
        try:
            yield sessao
        finally:
            sessao.close()

    app.dependency_overrides[get_db] = _get_db_teste
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def enviar_webhook(client: TestClient) -> Callable[..., httpx.Response]:
    """Envia `POST /webhooks/asaas` com corpo cru (Decimal literal) e token opcional."""

    def _enviar(
        payload: dict[str, Any],
        *,
        token: str | None = TOKEN_WEBHOOK,
    ) -> httpx.Response:
        cabecalhos = {"Content-Type": "application/json"}
        if token is not None:
            cabecalhos["asaas-access-token"] = token
        return client.post(
            "/webhooks/asaas", content=json_com_decimais(payload), headers=cabecalhos
        )

    return _enviar
