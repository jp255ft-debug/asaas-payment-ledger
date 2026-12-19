"""Cenario 4 — conciliacao ativa e idempotencia entre reconcile e webhook atrasado."""

from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import text

from app.core.config import settings
from app.services import reconcile_service, webhook_service
from factories import (
    BASE_ASAAS,
    contar,
    linhas_do_ledger,
    payload_webhook,
    resposta_listagem,
    somas_por_evento,
)


def _pagamento(**overrides: Any) -> dict[str, Any]:
    """Objeto `payment` de `GET /v3/payments` com valores em `Decimal`."""
    dados: dict[str, Any] = {
        "id": "pay_rec0001",
        "status": "RECEIVED",
        "billingType": "PIX",
        "value": Decimal("19.99"),
        "netValue": Decimal("18.89"),
        "customer": "cus_rec0001",
        "dueDate": "2026-12-31",
    }
    dados.update(overrides)
    return dados


def _registrar_listagem(
    http_falso: Any,
    status: str,
    pagamentos: list[dict[str, Any]] | None = None,
    *,
    offset: int = 0,
    has_more: bool = False,
) -> None:
    """Mocka `GET /v3/payments` para o `status` indicado com a pagina informada."""
    http_falso.get(
        f"{BASE_ASAAS}/payments",
        params={"limit": 100, "offset": offset, "status": status},
    ).mock(
        return_value=resposta_listagem(
            pagamentos or [], has_more=has_more, offset=offset
        )
    )


def _estado_do_evento(db_session, event_id: str) -> tuple[bool, str | None]:
    """`(processed_at preenchido, process_error)` de um evento de webhook."""
    linha = db_session.execute(
        text(
            "SELECT processed_at IS NOT NULL, process_error FROM webhook_events "
            "WHERE event_id = :event_id"
        ),
        {"event_id": event_id},
    ).one()
    return bool(linha[0]), linha[1]


def _valores_do_ledger(db_session) -> int:
    """Quantidade de linhas em `ledger_entries`, forçando leitura nova do banco."""
    db_session.expire_all()
    return contar(db_session, "ledger_entries")


def test_reconcile_recupera_pagamento_sem_webhook(
    client, http_falso, db_session
) -> None:
    """Pagamento RECEIVED listado no Asaas sem webhook vira evento sintetico + ledger."""
    _registrar_listagem(http_falso, "RECEIVED", [_pagamento()])
    _registrar_listagem(http_falso, "CONFIRMED")

    resposta = client.post("/reconcile")

    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["checked_count"] == 1
    assert dados["recovered_count"] == 1
    assert dados["pending_processed"] == 0
    assert dados["pending_errors"] == 0
    assert dados["divergences"] == []
    assert dados["log_id"] is not None
    assert len(linhas_do_ledger(db_session)) == 5
    assert _estado_do_evento(db_session, "reconcile_pay_rec0001_RECEIVED") == (True, None)
    log = db_session.execute(
        text(
            "SELECT checked_count, recovered_count, "
            "details->'by_status'->'RECEIVED'->>'recovered' "
            "FROM reconciliation_logs ORDER BY id DESC"
        )
    ).one()
    assert tuple(log) == (1, 1, "1")
    assert client.get("/ledger").json()["summary"]["balance_cents"] == 0


def test_reconcile_segunda_execucao_nao_duplica(client, http_falso, db_session) -> None:
    """Repetir a conciliacao com o mesmo pagamento: `recovered_count=0` e zero linhas novas."""
    _registrar_listagem(http_falso, "RECEIVED", [_pagamento()])
    _registrar_listagem(http_falso, "CONFIRMED")

    primeira = client.post("/reconcile").json()
    segunda = client.post("/reconcile").json()

    assert primeira["recovered_count"] == 1
    assert segunda["checked_count"] == 1
    assert segunda["recovered_count"] == 0
    assert _valores_do_ledger(db_session) == 5
    assert contar(db_session, "webhook_events") == 1
    assert contar(db_session, "reconciliation_logs") == 2
    recuperados = db_session.execute(
        text("SELECT recovered_count FROM reconciliation_logs ORDER BY id")
    ).scalars().all()
    assert list(recuperados) == [1, 0]


def test_webhook_real_atrasado_apos_reconcile_nao_duplica(
    client, http_falso, db_session, enviar_webhook
) -> None:
    """Webhook real que chega DEPOIS do reconcile: evento novo, porem 0 linhas novas."""
    _registrar_listagem(http_falso, "RECEIVED", [_pagamento()])
    _registrar_listagem(http_falso, "CONFIRMED")
    assert client.post("/reconcile").json()["recovered_count"] == 1

    resposta = enviar_webhook(
        payload_webhook(
            event="PAYMENT_RECEIVED",
            event_id="evt_late0001",
            payment_id="pay_rec0001",
        )
    )

    assert resposta.status_code == 200
    assert resposta.json() == {"received": True, "duplicate": False}
    assert contar(db_session, "webhook_events") == 2
    assert _valores_do_ledger(db_session) == 5
    assert _estado_do_evento(db_session, "evt_late0001") == (True, None)
    assert all(valor == 0 for valor in somas_por_evento(db_session).values())


def test_reconcile_confirmed_recupera_so_reconhecimento(
    client, http_falso, db_session
) -> None:
    """Pagamento apenas CONFIRMED recupera o reconhecimento, sem caixa nem tarifa."""
    _registrar_listagem(http_falso, "RECEIVED")
    _registrar_listagem(
        http_falso,
        "CONFIRMED",
        [_pagamento(status="CONFIRMED", netValue=None)],
    )

    resposta = client.post("/reconcile")

    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["checked_count"] == 1
    assert dados["recovered_count"] == 1
    assert linhas_do_ledger(db_session) == [
        ("recognition", "asaas_receivable", "debit", 1999),
        ("recognition", "revenue", "credit", 1999),
    ]
    assert _estado_do_evento(db_session, "reconcile_pay_rec0001_CONFIRMED") == (True, None)
    assert all(valor == 0 for valor in somas_por_evento(db_session).values())


def test_reconcile_processa_eventos_pendentes(client, http_falso, db_session) -> None:
    """Evento gravado sem `processed_at` e reprocessado pela conciliacao (etapa a)."""
    _registrar_listagem(http_falso, "RECEIVED")
    _registrar_listagem(http_falso, "CONFIRMED")
    payload = payload_webhook(event_id="evt_pend0001", payment_id="pay_pend0001")
    recebido = webhook_service.receber_evento(
        db_session,
        event_id="evt_pend0001",
        event_type="PAYMENT_RECEIVED",
        payment_id="pay_pend0001",
        raw_payload=webhook_service.payload_para_jsonb(payload),
    )
    assert recebido.inserted is True
    assert contar(db_session, "ledger_entries") == 0

    resposta = client.post("/reconcile")

    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["checked_count"] == 0
    assert dados["pending_processed"] == 1
    assert dados["pending_errors"] == 0
    assert _valores_do_ledger(db_session) == 5
    assert _estado_do_evento(db_session, "evt_pend0001") == (True, None)


def test_reconcile_pagina_resultados(http_falso, db_session) -> None:
    """`hasMore=true` avanca o `offset` e recupera os pagamentos das duas paginas."""
    _registrar_listagem(
        http_falso, "RECEIVED", [_pagamento(id="pay_pag0001")], offset=0, has_more=True
    )
    _registrar_listagem(
        http_falso,
        "RECEIVED",
        [_pagamento(id="pay_pag0002", value=Decimal("50.00"), netValue=Decimal("48.50"))],
        offset=1,
    )
    _registrar_listagem(http_falso, "CONFIRMED")

    resultado = reconcile_service.run(db_session)

    assert resultado.checked_count == 2
    assert resultado.recovered_count == 2
    assert resultado.pending_processed == 0
    assert resultado.divergences == []
    assert resultado.log_id is not None
    assert _valores_do_ledger(db_session) == 10
    assert all(valor == 0 for valor in somas_por_evento(db_session).values())


def test_reconcile_erro_asaas_vira_502_e_log_sanitizado(
    client, http_falso, db_session
) -> None:
    """HTTP 500 do Asaas -> 502 sem segredo na resposta nem no log da conciliacao."""
    http_falso.get(
        f"{BASE_ASAAS}/payments",
        params={"limit": 100, "offset": 0, "status": "RECEIVED"},
    ).mock(
        return_value=httpx.Response(
            500, json={"errors": [{"code": "internal", "description": "falha simulada"}]}
        )
    )

    resposta = client.post("/reconcile")

    assert resposta.status_code == 502
    assert settings.ASAAS_API_KEY not in resposta.text
    assert _valores_do_ledger(db_session) == 0
    detalhes = db_session.execute(
        text("SELECT details::text FROM reconciliation_logs ORDER BY id DESC")
    ).scalar_one()
    assert "HTTP 500" in detalhes
    assert settings.ASAAS_API_KEY not in detalhes

