"""Conciliacao ativa (Fase 6): recupera pagamentos que o webhook nao trouxe.

`run(db)` executa tres etapas:
(a) reprocessa `webhook_events` pendentes (`processed_at IS NULL`) via `payment_service`;
(b) consulta `GET /v3/payments?status=RECEIVED|CONFIRMED` (paginado, `limit<=100`) e,
    para cada pagamento pago sem lancamento, grava evento sintetico
    `reconcile_<payment_id>_<status>` (mesma trava UNIQUE) e processa no ledger;
(c) grava `reconciliation_logs` com `checked_count`, `recovered_count` e `details`.

Sincrono; a unica chamada externa e o GET paginado no Asaas Sandbox. Divergencias
(ex.: `value` local != Asaas, `refund_orphan`) vao para `details.divergences`.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.tables import ENTRY_TYPE_RECOGNITION, ENTRY_TYPE_SETTLEMENT
from app.repositories import payment_repo
from app.schemas.payment_schemas import reais_para_centavos
from app.services import payment_service, webhook_service
from app.services.asaas_client import LIMITE_MAXIMO_LISTAGEM, AsaasClient, AsaasError

logger = logging.getLogger(__name__)

_MAX_PAGINAS = 20
_PENDENTES_LIMITE = 100
# (status do Asaas, evento sintetico, entry_type que indica "ja lancado")
_STATUS_EVENTOS: tuple[tuple[str, str, str], ...] = (
    ("RECEIVED", "PAYMENT_RECEIVED", ENTRY_TYPE_SETTLEMENT),
    ("CONFIRMED", "PAYMENT_CONFIRMED", ENTRY_TYPE_RECOGNITION),
)


@dataclass
class ReconcileResult:
    """Resumo da conciliacao, devolvido por `run` e pela rota `POST /reconcile`."""

    checked_count: int = 0
    recovered_count: int = 0
    pending_processed: int = 0
    pending_errors: int = 0
    divergences: list[dict[str, Any]] = field(default_factory=list)
    log_id: int | None = None


def _recuperar_pagamento(
    db: Session, pagamento: dict[str, Any], status: str, event_type: str, entry_type: str
) -> tuple[str, list[dict[str, Any]]]:
    """Recupera um pagamento listado no Asaas; devolve `(recovered|skipped, divergencias)`."""
    divergencias: list[dict[str, Any]] = []
    payment_id = str(pagamento.get("id") or "")
    if not payment_id:
        divergencias.append({"kind": "payment_id_missing"})
        return "skipped", divergencias
    try:
        valor_cents = reais_para_centavos(pagamento.get("value"))
    except (TypeError, ValueError):
        divergencias.append({"kind": "payment_value_missing", "payment_id": payment_id})
        return "skipped", divergencias
    cobranca = payment_repo.get_charge_by_asaas_id(db, payment_id)
    if cobranca is not None:
        if cobranca.amount_cents != valor_cents:
            divergencias.append(
                {
                    "kind": "value_mismatch",
                    "payment_id": payment_id,
                    "local_amount_cents": cobranca.amount_cents,
                    "asaas_amount_cents": valor_cents,
                }
            )
        if entry_type in payment_repo.list_ledger_entry_types_by_charge(db, cobranca.id):
            return "skipped", divergencias
    if status == "RECEIVED" and pagamento.get("netValue") is None:
        divergencias.append(
            {"kind": "net_value_missing", "payment_id": payment_id, "amount_cents": valor_cents}
        )
        return "skipped", divergencias
    event_id = f"reconcile_{payment_id}_{status}"
    payload = webhook_service.payload_para_jsonb(
        {"source": "reconciliation", "event": event_type, "payment": pagamento}
    )
    payment_repo.insert_webhook_event(
        db, event_id=event_id, event_type=event_type, payment_id=payment_id, raw_payload=payload
    )
    evento = payment_repo.get_webhook_event_by_event_id(db, event_id)
    db.commit()
    if evento is None or evento.processed_at is not None:
        # Evento sintetico ja consumido numa execucao anterior: nada novo a lancar.
        return "skipped", divergencias
    try:
        outcome = payment_service.process_event(db, evento)
    except Exception as exc:
        db.rollback()
        logger.error(
            "falha ao processar evento sintetico event_id=%s (%s)", event_id, type(exc).__name__
        )
        divergencias.append({"kind": "synthetic_event_failed", "event_id": event_id})
        return "skipped", divergencias
    if outcome.result == "posted":
        logger.info(
            "pagamento recuperado na conciliacao: payment_id=%s status=%s event_id=%s",
            payment_id,
            status,
            event_id,
        )
        return "recovered", divergencias
    return "skipped", divergencias


def _reconciliar_status(
    db: Session,
    client: AsaasClient,
    status: str,
    event_type: str,
    entry_type: str,
    divergencias: list[dict[str, Any]],
) -> dict[str, int]:
    """Percorre `GET /payments?status=<status>` paginado; devolve contadores da etapa."""
    checked = recovered = skipped = 0
    offset = 0
    for _pagina in range(_MAX_PAGINAS):
        resposta = client.list_payments(status=status, limit=LIMITE_MAXIMO_LISTAGEM, offset=offset)
        dados = resposta.get("data") if isinstance(resposta, dict) else None
        if not isinstance(dados, list) or not dados:
            break
        for pagamento in dados:
            if not isinstance(pagamento, dict):
                continue
            checked += 1
            resultado, achados = _recuperar_pagamento(
                db, pagamento, status, event_type, entry_type
            )
            divergencias.extend(achados)
            if resultado == "recovered":
                recovered += 1
            else:
                skipped += 1
        offset += len(dados)
        if not resposta.get("hasMore"):
            break
    else:
        divergencias.append(
            {"kind": "pagination_cap_reached", "status": status, "checked": checked}
        )
    return {"checked": checked, "recovered": recovered, "skipped": skipped}


def run(db: Session, *, client: AsaasClient | None = None) -> ReconcileResult:
    """Executa a conciliacao ativa completa (etapas a, b e c) e devolve o resumo."""
    cliente = client or AsaasClient()
    resultado = ReconcileResult()
    pendentes = payment_service.processar_pendentes(db, limit=_PENDENTES_LIMITE)
    resultado.pending_processed = pendentes.processed
    resultado.pending_errors = pendentes.errors
    por_status: dict[str, dict[str, int]] = {}
    try:
        for status, event_type, entry_type in _STATUS_EVENTOS:
            contadores = _reconciliar_status(
                db, cliente, status, event_type, entry_type, resultado.divergences
            )
            resultado.checked_count += contadores["checked"]
            resultado.recovered_count += contadores["recovered"]
            por_status[status] = contadores
    except AsaasError as exc:
        db.rollback()
        payment_repo.insert_reconciliation_log(
            db,
            checked_count=resultado.checked_count,
            recovered_count=resultado.recovered_count,
            details={
                "asaas_error": str(exc)[:300],
                "by_status": por_status,
                "pending": {"processed": pendentes.processed, "errors": pendentes.errors},
                "divergences": resultado.divergences,
            },
            finished_at=datetime.now(timezone.utc),
        )
        db.commit()
        logger.warning("conciliacao interrompida por erro do Asaas: %s", type(exc).__name__)
        raise
    log = payment_repo.insert_reconciliation_log(
        db,
        checked_count=resultado.checked_count,
        recovered_count=resultado.recovered_count,
        details={
            "pending": {"processed": pendentes.processed, "errors": pendentes.errors},
            "by_status": por_status,
            "divergences": resultado.divergences,
        },
        finished_at=datetime.now(timezone.utc),
    )
    db.commit()
    resultado.log_id = log.id
    logger.info(
        "conciliacao concluida: checked=%s recovered=%s pending=%s",
        resultado.checked_count,
        resultado.recovered_count,
        resultado.pending_processed,
    )
    return resultado
