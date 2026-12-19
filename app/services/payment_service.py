"""Motor de lancamentos contabeis em partidas dobradas (Fase 6).

- Sincrono e sem chamada externa: webhook e conciliacao so tocam o banco local.
- Dinheiro em `int` centavos; a unica conversao vive em `ledger_rules` (via
  `payment_schemas.reais_para_centavos`).
- Partidas dobradas: cada evento fecha exatamente em 0 (soma assinada verificada).
- Idempotencia: `processed_at` preenchido -> nada a fazer; duplicata de lancamento e
  absorvida pelos indices unicos (`ON CONFLICT DO NOTHING`), nunca erro 500.
- Transacao por evento: `commit()`/`rollback()` ficam aqui, nunca no repositorio.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.tables import (
    ENTRY_TYPE_RECOGNITION,
    ENTRY_TYPE_REFUND,
    ENTRY_TYPE_SETTLEMENT,
    Charge,
    LedgerEntry,
    WebhookEvent,
)
from app.repositories import payment_repo
from app.services import ledger_rules
from app.services.ledger_rules import PagamentoInfo

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessOutcome:
    """Resultado de um evento: `posted`, `duplicate` (ja existia) ou `skipped`."""

    event_id: str
    result: str
    error: str | None = None
    inserted_entries: int = 0


@dataclass(frozen=True)
class PendentesResult:
    """Resumo de `processar_pendentes`: eventos concluidos e falhas inesperadas."""

    processed: int = 0
    errors: int = 0


@dataclass(frozen=True)
class LedgerView:
    """Visao de `GET /ledger`: lancamentos + totais globais por conta (centavos)."""

    entries: list[LedgerEntry]
    by_account: list[tuple[str, int, int]]
    total_debit_cents: int
    total_credit_cents: int
    balance_cents: int


def _resolver_cobranca(db: Session, info: PagamentoInfo) -> Charge:
    """Devolve a `Charge` do pagamento; cria o espelho local se o pagamento for externo."""
    return payment_repo.ensure_charge(
        db,
        {
            "asaas_payment_id": info.payment_id,
            "asaas_customer_id": info.customer_id,
            "billing_type": info.billing_type,
            "amount_cents": info.total_cents,
            "status": info.status,
            "due_date": info.due_date,
        },
    )


def _garantir_soma_zero(db: Session, evento: WebhookEvent) -> None:
    """Invariante das partidas dobradas: a soma assinada do evento tem de ser 0."""
    somatorio = payment_repo.sum_ledger_by_event(db, evento.id)
    if somatorio != 0:
        raise RuntimeError(
            f"partidas dobradas violadas no evento {evento.event_id}: soma {somatorio}"
        )


def _lancar_confirmado(db: Session, evento: WebhookEvent, info: PagamentoInfo) -> ProcessOutcome:
    """CONFIRMED: reconhecimento de receita (D asaas_receivable / C revenue)."""
    cobranca = _resolver_cobranca(db, info)
    tipos = payment_repo.list_ledger_entry_types_by_charge(db, cobranca.id)
    if ENTRY_TYPE_RECOGNITION in tipos:
        return ProcessOutcome(evento.event_id, "duplicate")
    inseridos = payment_repo.insert_ledger_entries(
        db, ledger_rules.par_reconhecimento(evento.id, cobranca.id, info.total_cents)
    )
    _garantir_soma_zero(db, evento)
    if cobranca.status == "PENDING":
        payment_repo.update_charge_status(db, cobranca, status="CONFIRMED")
    return ProcessOutcome(evento.event_id, "posted", inserted_entries=inseridos)


def _lancar_recebido(db: Session, evento: WebhookEvent, info: PagamentoInfo) -> ProcessOutcome:
    """RECEIVED: garante o reconhecimento e lanca a liquidacao (caixa liquido + tarifa)."""
    liquido = info.liquido_cents
    if liquido is None:
        return ProcessOutcome(evento.event_id, "skipped", "netValue ausente no payload")
    if liquido < 0 or liquido > info.total_cents:
        return ProcessOutcome(evento.event_id, "skipped", "netValue fora de 0..value")
    cobranca = _resolver_cobranca(db, info)
    tipos = payment_repo.list_ledger_entry_types_by_charge(db, cobranca.id)
    if ENTRY_TYPE_SETTLEMENT in tipos:
        return ProcessOutcome(evento.event_id, "duplicate")
    linhas = ledger_rules.par_liquidacao(evento.id, cobranca.id, info.total_cents, liquido)
    if ENTRY_TYPE_RECOGNITION not in tipos:
        linhas = ledger_rules.par_reconhecimento(evento.id, cobranca.id, info.total_cents) + linhas
    inseridos = payment_repo.insert_ledger_entries(db, linhas)
    _garantir_soma_zero(db, evento)
    payment_repo.update_charge_status(db, cobranca, status="RECEIVED", net_amount_cents=liquido)
    return ProcessOutcome(evento.event_id, "posted", inserted_entries=inseridos)


def _lancar_estornado(db: Session, evento: WebhookEvent, info: PagamentoInfo) -> ProcessOutcome:
    """REFUNDED: estorna revenue contra caixa (liquidado) ou recebivel (so confirmado)."""
    cobranca = _resolver_cobranca(db, info)
    tipos = payment_repo.list_ledger_entry_types_by_charge(db, cobranca.id)
    if ENTRY_TYPE_REFUND in tipos:
        return ProcessOutcome(evento.event_id, "duplicate")
    if ENTRY_TYPE_SETTLEMENT in tipos or ENTRY_TYPE_RECOGNITION in tipos:
        linhas = ledger_rules.par_estorno(
            evento.id,
            cobranca.id,
            info.total_cents,
            liquidado=ENTRY_TYPE_SETTLEMENT in tipos,
        )
        inseridos = payment_repo.insert_ledger_entries(db, linhas)
        _garantir_soma_zero(db, evento)
        payment_repo.update_charge_status(db, cobranca, status="REFUNDED")
        return ProcessOutcome(evento.event_id, "posted", inserted_entries=inseridos)
    # Orfao: sem lancamento previo nao ha o que estornar; registra divergencia.
    payment_repo.insert_reconciliation_log(
        db,
        checked_count=1,
        recovered_count=0,
        details={
            "kind": "refund_orphan",
            "event_id": evento.event_id,
            "payment_id": info.payment_id,
            "amount_cents": info.total_cents,
        },
        finished_at=datetime.now(timezone.utc),
    )
    payment_repo.update_charge_status(db, cobranca, status="REFUNDED")
    logger.warning(
        "estorno orfao sem lancamento: event_id=%s payment_id=%s",
        evento.event_id,
        info.payment_id,
    )
    return ProcessOutcome(evento.event_id, "skipped", "refund_orphan")


def _processar_evento(db: Session, evento: WebhookEvent) -> ProcessOutcome:
    """Aplica as regras contabeis do evento (sem commit) e devolve o resultado."""
    if evento.event_type not in ledger_rules.EVENTOS_COM_LANCAMENTO:
        return ProcessOutcome(evento.event_id, "skipped")
    info, motivo = ledger_rules.interpretar_payload(evento.raw_payload, evento.payment_id)
    if info is None:
        return ProcessOutcome(evento.event_id, "skipped", motivo)
    if evento.event_type == ledger_rules.EVENTO_CONFIRMED:
        return _lancar_confirmado(db, evento, info)
    if evento.event_type == ledger_rules.EVENTO_RECEIVED:
        return _lancar_recebido(db, evento, info)
    return _lancar_estornado(db, evento, info)


def process_event(db: Session, evento: WebhookEvent) -> ProcessOutcome:
    """Processa um evento em transacao propria; idempotente por `processed_at`."""
    if evento.processed_at is not None:
        return ProcessOutcome(evento.event_id, "duplicate")
    event_id = evento.event_id
    try:
        outcome = _processar_evento(db, evento)
        payment_repo.mark_webhook_event_processed(db, evento, error=outcome.error)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("falha ao processar evento event_id=%s (%s)", event_id, type(exc).__name__)
        raise
    logger.info("evento processado: event_id=%s resultado=%s", event_id, outcome.result)
    return outcome


def processar_evento_recebido(db: Session, *, event_id: str) -> ProcessOutcome | None:
    """Processa o evento recem-gravado pelo webhook, sem chamada externa.

    Falha aqui e engolida: o webhook responde 200 e o evento fica pendente
    (`processed_at IS NULL`) para a proxima conciliacao.
    """
    try:
        evento = payment_repo.get_webhook_event_by_event_id(db, event_id)
        if evento is None or evento.processed_at is not None:
            return None
        return process_event(db, evento)
    except Exception as exc:
        db.rollback()
        logger.error(
            "webhook sem processamento imediato: event_id=%s (%s)", event_id, type(exc).__name__
        )
        return None


def processar_pendentes(db: Session, *, limit: int = 100) -> PendentesResult:
    """Reprocessa eventos com `processed_at IS NULL`, cada um em transacao propria.

    A selecao usa `FOR UPDATE SKIP LOCKED` para dois workers nao pegarem o mesmo
    lote; o lock e solto em seguida e cada evento e relido antes de processar.
    """
    eventos = payment_repo.list_pending_webhook_events(db, limit=limit, for_update=True)
    ids_publicos = [evento.event_id for evento in eventos]
    db.rollback()
    processados = 0
    erros = 0
    for event_id in ids_publicos:
        evento = payment_repo.get_webhook_event_by_event_id(db, event_id)
        if evento is None or evento.processed_at is not None:
            continue
        try:
            process_event(db, evento)
        except Exception:
            erros += 1
            continue
        processados += 1
    return PendentesResult(processed=processados, errors=erros)


def consultar_ledger(db: Session, *, limit: int = 200) -> LedgerView:
    """Le os lancamentos (ate `limit`) e os totais globais por conta."""
    entries = payment_repo.list_ledger_entries(db, limit=limit)
    by_account = payment_repo.ledger_totals_by_account(db)
    total_debito = sum(debito for _, debito, _ in by_account)
    total_credito = sum(credito for _, _, credito in by_account)
    return LedgerView(
        entries=entries,
        by_account=by_account,
        total_debit_cents=total_debito,
        total_credit_cents=total_credito,
        balance_cents=total_debito - total_credito,
    )
