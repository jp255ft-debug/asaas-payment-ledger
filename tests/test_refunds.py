"""Cenario 5 — estorno (`PAYMENT_REFUNDED`) nos tres cenarios contabeis."""

from sqlalchemy import text

from factories import contar, linhas_do_ledger, payload_webhook, somas_por_evento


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


def _status_da_cobranca(db_session, payment_id: str) -> str:
    """`status` da cobranca local."""
    return db_session.execute(
        text("SELECT status FROM charges WHERE asaas_payment_id = :pid"), {"pid": payment_id}
    ).scalar_one()


def test_estorno_apos_liquidacao_mantem_tarifa(client, enviar_webhook, db_session) -> None:
    """Pago e depois estornado: D revenue / C cash_available; a tarifa do Asaas fica."""
    enviar_webhook(payload_webhook(event_id="evt_rf0001", payment_id="pay_rf0001"))
    resposta = enviar_webhook(
        payload_webhook(
            event="PAYMENT_REFUNDED",
            event_id="evt_rf0002",
            payment_id="pay_rf0001",
            status="REFUNDED",
        )
    )
    assert resposta.status_code == 200
    linhas = linhas_do_ledger(db_session)
    assert len(linhas) == 7
    assert linhas[-2:] == [
        ("refund", "revenue", "debit", 1999),
        ("refund", "cash_available", "credit", 1999),
    ]
    assert [linha for linha in linhas if linha[1] == "fee_expense"] == [
        ("settlement", "fee_expense", "debit", 110)
    ]
    assert _status_da_cobranca(db_session, "pay_rf0001") == "REFUNDED"
    assert somas_por_evento(db_session) == {"evt_rf0001": 0, "evt_rf0002": 0}


def test_estorno_apos_apenas_confirmado_nao_usa_caixa(
    client, enviar_webhook, db_session
) -> None:
    """Confirmado e estornado: D revenue / C asaas_receivable, sem caixa negativo."""
    enviar_webhook(
        payload_webhook(
            event="PAYMENT_CONFIRMED",
            event_id="evt_rf1001",
            payment_id="pay_rf1001",
            status="CONFIRMED",
            net_value=None,
        )
    )
    resposta = enviar_webhook(
        payload_webhook(
            event="PAYMENT_REFUNDED",
            event_id="evt_rf1002",
            payment_id="pay_rf1001",
            status="REFUNDED",
        )
    )
    assert resposta.status_code == 200
    linhas = linhas_do_ledger(db_session)
    assert len(linhas) == 4
    assert linhas[-2:] == [
        ("refund", "revenue", "debit", 1999),
        ("refund", "asaas_receivable", "credit", 1999),
    ]
    assert [linha for linha in linhas if linha[1] == "cash_available"] == []
    assert _status_da_cobranca(db_session, "pay_rf1001") == "REFUNDED"
    assert somas_por_evento(db_session) == {"evt_rf1001": 0, "evt_rf1002": 0}


def test_estorno_orfao_nao_lanca_e_registra_divergencia(
    client, enviar_webhook, db_session
) -> None:
    """Estorno sem lancamento previo: 200, 0 linhas, `refund_orphan` no evento e no log."""
    resposta = enviar_webhook(
        payload_webhook(
            event="PAYMENT_REFUNDED",
            event_id="evt_rf9001",
            payment_id="pay_rf9001",
            status="REFUNDED",
        )
    )
    assert resposta.status_code == 200
    assert contar(db_session, "ledger_entries") == 0
    assert _estado_do_evento(db_session, "evt_rf9001") == (True, "refund_orphan")
    log = db_session.execute(
        text(
            "SELECT checked_count, recovered_count, details->>'kind', details->>'payment_id' "
            "FROM reconciliation_logs"
        )
    ).one()
    assert tuple(log) == (1, 0, "refund_orphan", "pay_rf9001")
    assert _status_da_cobranca(db_session, "pay_rf9001") == "REFUNDED"


def test_reenvio_do_estorno_nao_duplica(client, enviar_webhook, db_session) -> None:
    """Novo `evt_...` de estorno para cobranca ja estornada nao cria linhas novas."""
    enviar_webhook(payload_webhook(event_id="evt_rf8001", payment_id="pay_rf8001"))
    enviar_webhook(
        payload_webhook(
            event="PAYMENT_REFUNDED",
            event_id="evt_rf8002",
            payment_id="pay_rf8001",
            status="REFUNDED",
        )
    )
    reenvio = enviar_webhook(
        payload_webhook(
            event="PAYMENT_REFUNDED",
            event_id="evt_rf8003",
            payment_id="pay_rf8001",
            status="REFUNDED",
        )
    )
    assert reenvio.status_code == 200
    assert reenvio.json() == {"received": True, "duplicate": False}
    assert contar(db_session, "ledger_entries") == 7
    assert _estado_do_evento(db_session, "evt_rf8003") == (True, None)
    assert all(valor == 0 for valor in somas_por_evento(db_session).values())
