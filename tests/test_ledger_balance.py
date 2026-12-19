"""Cenario 3 — ledger em partidas dobradas: fora de ordem, soma zero e append-only."""

import pytest
from sqlalchemy import select, text

from app.models.tables import LedgerEntry
from app.repositories import payment_repo
from factories import contar, linhas_do_ledger, payload_webhook, somas_por_evento

PARES_RECONHECIMENTO = [
    ("recognition", "asaas_receivable", "debit", 1999),
    ("recognition", "revenue", "credit", 1999),
]
PARES_LIQUIDACAO = [
    ("settlement", "cash_available", "debit", 1889),
    ("settlement", "fee_expense", "debit", 110),
    ("settlement", "asaas_receivable", "credit", 1999),
]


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


def _cobranca(db_session, payment_id: str) -> tuple[str, int, int | None]:
    """`(status, amount_cents, net_amount_cents)` da cobranca local."""
    linha = db_session.execute(
        text(
            "SELECT status, amount_cents, net_amount_cents FROM charges "
            "WHERE asaas_payment_id = :pid"
        ),
        {"pid": payment_id},
    ).one()
    return linha[0], int(linha[1]), None if linha[2] is None else int(linha[2])


def test_received_antes_de_confirmed_gera_reconhecimento_e_liquidacao(
    client, enviar_webhook, db_session
) -> None:
    """`PAYMENT_RECEIVED` sem `CONFIRMED` previo lanca as 5 linhas e ignora o tardio."""
    recebido = enviar_webhook(payload_webhook(event_id="evt_oo0001", payment_id="pay_oo0001"))
    assert recebido.status_code == 200
    assert linhas_do_ledger(db_session) == PARES_RECONHECIMENTO + PARES_LIQUIDACAO
    assert _cobranca(db_session, "pay_oo0001") == ("RECEIVED", 1999, 1889)

    tardio = enviar_webhook(
        payload_webhook(
            event="PAYMENT_CONFIRMED",
            event_id="evt_oo0002",
            payment_id="pay_oo0001",
            status="CONFIRMED",
        )
    )
    assert tardio.status_code == 200
    assert tardio.json() == {"received": True, "duplicate": False}
    assert contar(db_session, "ledger_entries") == 5
    assert _estado_do_evento(db_session, "evt_oo0002") == (True, None)
    assert somas_por_evento(db_session) == {"evt_oo0001": 0, "evt_oo0002": 0}


def test_confirmed_depois_received_liquida_caixa_e_tarifa(
    client, enviar_webhook, db_session
) -> None:
    """Fluxo normal: `CONFIRMED` (2 linhas) e depois `RECEIVED` (+3 linhas = 5)."""
    confirmado = enviar_webhook(
        payload_webhook(
            event="PAYMENT_CONFIRMED",
            event_id="evt_nm0001",
            payment_id="pay_nm0001",
            status="CONFIRMED",
            net_value=None,
        )
    )
    assert confirmado.status_code == 200
    assert linhas_do_ledger(db_session) == PARES_RECONHECIMENTO
    assert _cobranca(db_session, "pay_nm0001") == ("CONFIRMED", 1999, None)

    recebido = enviar_webhook(payload_webhook(event_id="evt_nm0002", payment_id="pay_nm0001"))
    assert recebido.status_code == 200
    assert linhas_do_ledger(db_session) == PARES_RECONHECIMENTO + PARES_LIQUIDACAO
    assert _cobranca(db_session, "pay_nm0001") == ("RECEIVED", 1999, 1889)
    assert somas_por_evento(db_session) == {"evt_nm0001": 0, "evt_nm0002": 0}


def test_soma_zero_por_evento_e_global_e_get_ledger(client, enviar_webhook, db_session) -> None:
    """Ciclo completo (confirmado + recebido + fora de ordem + estorno) fecha em zero."""
    enviar_webhook(
        payload_webhook(
            event="PAYMENT_CONFIRMED",
            event_id="evt_sz0001",
            payment_id="pay_sz0001",
            status="CONFIRMED",
            net_value=None,
        )
    )
    enviar_webhook(payload_webhook(event_id="evt_sz0002", payment_id="pay_sz0001"))
    enviar_webhook(payload_webhook(event_id="evt_sz0003", payment_id="pay_sz0002"))
    enviar_webhook(
        payload_webhook(
            event="PAYMENT_REFUNDED",
            event_id="evt_sz0004",
            payment_id="pay_sz0002",
            status="REFUNDED",
        )
    )

    somas = somas_por_evento(db_session)
    assert set(somas) == {"evt_sz0001", "evt_sz0002", "evt_sz0003", "evt_sz0004"}
    assert all(valor == 0 for valor in somas.values())

    resposta = client.get("/ledger")
    assert resposta.status_code == 200
    dados = resposta.json()
    resumo = dados["summary"]
    assert resumo["balance_cents"] == 0
    assert resumo["total_debit_cents"] == resumo["total_credit_cents"] == 9995
    assert len(dados["entries"]) == contar(db_session, "ledger_entries") == 12
    por_conta = {item["account"]: item for item in resumo["by_account"]}
    assert por_conta["asaas_receivable"]["balance_cents"] == 0
    assert por_conta["cash_available"]["balance_cents"] == 1779
    assert por_conta["fee_expense"]["balance_cents"] == 220
    assert por_conta["revenue"]["balance_cents"] == -1999


def test_ledger_append_only_bloqueia_update_e_delete_orm(
    client, enviar_webhook, db_session
) -> None:
    """`ledger_entries` e imutavel: ORM bloqueia UPDATE/DELETE e o repo nao os expoe."""
    enviar_webhook(payload_webhook(event_id="evt_ao0001", payment_id="pay_ao0001"))
    antes = linhas_do_ledger(db_session)

    entrada = db_session.execute(select(LedgerEntry).order_by(LedgerEntry.id)).scalars().first()
    assert entrada is not None
    with pytest.raises(RuntimeError, match="nao e permitido apagar"):
        db_session.delete(entrada)
        db_session.flush()
    db_session.rollback()

    entrada = db_session.execute(select(LedgerEntry).order_by(LedgerEntry.id)).scalars().first()
    assert entrada is not None
    with pytest.raises(RuntimeError, match="compensatorio"):
        entrada.amount_cents = 1
        db_session.flush()
    db_session.rollback()

    assert linhas_do_ledger(db_session) == antes
    proibidos = {
        nome for nome in dir(payment_repo) if nome.startswith(("update_ledger", "delete_ledger"))
    }
    assert proibidos == set()

