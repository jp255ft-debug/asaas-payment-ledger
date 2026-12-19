"""Cenario 2 — seguranca do webhook (token em tempo constante) e idempotencia concorrente."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import app
from factories import (
    TOKEN_WEBHOOK,
    contar,
    json_com_decimais,
    payload_webhook,
    somas_por_evento,
)

CABECALHOS_BASE = {"Content-Type": "application/json"}


def test_webhook_sem_token_401(client, enviar_webhook, db_session) -> None:
    """Header `asaas-access-token` ausente -> 401 e nada gravado."""
    resposta = enviar_webhook(payload_webhook(), token=None)
    assert resposta.status_code == 401
    assert contar(db_session, "webhook_events") == 0


@pytest.mark.parametrize("token", ["token-errado", f"Bearer {TOKEN_WEBHOOK}", ""])
def test_webhook_token_invalido_401(client, enviar_webhook, db_session, token: str) -> None:
    """Token divergente (inclusive com prefixo Bearer) -> 401 e nada gravado."""
    resposta = enviar_webhook(payload_webhook(), token=token)
    assert resposta.status_code == 401
    assert contar(db_session, "webhook_events") == 0
    assert contar(db_session, "ledger_entries") == 0


def test_webhook_token_valido_200_e_ledger_local(client, enviar_webhook, db_session) -> None:
    """Token valido -> 200 com `duplicate=false`, 1 evento e 5 lancamentos (RECEIVED)."""
    resposta = enviar_webhook(payload_webhook())
    assert resposta.status_code == 200
    assert resposta.json() == {"received": True, "duplicate": False}
    assert contar(db_session, "webhook_events") == 1
    assert contar(db_session, "ledger_entries") == 5
    assert somas_por_evento(db_session) == {"evt_teste0001": 0}


def _disparar_webhook(payload: dict[str, Any]) -> tuple[int, bool]:
    """Envia um webhook em thread propria (novo `TestClient`, sem lifespan)."""
    cliente = TestClient(app)
    resposta = cliente.post(
        "/webhooks/asaas",
        content=json_com_decimais(payload),
        headers={**CABECALHOS_BASE, "asaas-access-token": TOKEN_WEBHOOK},
    )
    return resposta.status_code, bool(resposta.json().get("duplicate"))


def test_dez_webhooks_identicos_concorrentes(client, db_session) -> None:
    """10 entregas simultaneas do mesmo `evt_...` = 10x 200, 1 evento, 1 jogo de lancamentos."""
    payload = payload_webhook(
        event="PAYMENT_RECEIVED", event_id="evt_conc0001", payment_id="pay_conc0001"
    )
    with ThreadPoolExecutor(max_workers=10) as executor:
        resultados = list(executor.map(lambda _: _disparar_webhook(payload), range(10)))

    assert [status for status, _ in resultados] == [200] * 10
    assert sum(1 for _, duplicado in resultados if not duplicado) == 1
    assert contar(db_session, "webhook_events") == 1
    assert contar(db_session, "ledger_entries") == 5
    assert contar(db_session, "charges") == 1
    assert somas_por_evento(db_session) == {"evt_conc0001": 0}


def test_reenvio_sequencial_duplicate_true(client, enviar_webhook, db_session) -> None:
    """Segundo envio do mesmo `evt_...` -> 200 `duplicate=true` sem novas linhas."""
    payload = payload_webhook(event_id="evt_seq0001", payment_id="pay_seq0001")
    primeiro = enviar_webhook(payload)
    segundo = enviar_webhook(payload)

    assert primeiro.status_code == 200
    assert primeiro.json() == {"received": True, "duplicate": False}
    assert segundo.status_code == 200
    assert segundo.json() == {"received": True, "duplicate": True}
    assert contar(db_session, "webhook_events") == 1
    assert contar(db_session, "ledger_entries") == 5
    assert contar(db_session, "charges") == 1


def test_evento_sem_lancamento_processado_sem_linhas(
    client, enviar_webhook, db_session
) -> None:
    """`PAYMENT_CREATED` e aceito (200), marca `processed_at` e nao cria lancamento."""
    resposta = enviar_webhook(
        payload_webhook(
            event="PAYMENT_CREATED",
            event_id="evt_cri0001",
            payment_id="pay_cri0001",
            status="PENDING",
            net_value=None,
        )
    )
    assert resposta.status_code == 200
    assert contar(db_session, "webhook_events") == 1
    assert contar(db_session, "ledger_entries") == 0
    linha = db_session.execute(
        text(
            "SELECT processed_at IS NOT NULL, process_error FROM webhook_events "
            "WHERE event_id = 'evt_cri0001'"
        )
    ).one()
    assert tuple(linha) == (True, None)
