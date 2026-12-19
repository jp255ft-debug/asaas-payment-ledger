"""Acesso ao banco: UNICO modulo autorizado a usar `Session`/SQL.

Regras:
- 100% sincrono (SQLAlchemy 2.x + psycopg v3); nada de `async`/`await`.
- Nao chama `commit()`; apenas `flush()`. O commit da unidade de trabalho fica
  no servico, para os lancamentos de um mesmo evento irem em uma unica transacao.
- `ledger_entries` e append-only: nao existe funcao de update/delete aqui.
- Duplicatas sao ignoradas com `ON CONFLICT DO NOTHING`, nunca erro 500.
"""

from collections.abc import Sequence
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.tables import Charge, LedgerEntry, ReconciliationLog, WebhookEvent


def create_charge(
    db: Session,
    *,
    asaas_payment_id: str,
    asaas_customer_id: str | None,
    billing_type: str,
    amount_cents: int,
    status: str,
    due_date: date | None = None,
    external_reference: str | None = None,
    description: str | None = None,
) -> Charge:
    """Cria uma cobranca local (sem commit) e devolve a instancia persistida."""
    charge = Charge(
        asaas_payment_id=asaas_payment_id,
        asaas_customer_id=asaas_customer_id,
        billing_type=billing_type,
        amount_cents=amount_cents,
        status=status,
        due_date=due_date,
        external_reference=external_reference,
        description=description,
    )
    db.add(charge)
    db.flush()
    return charge


def get_charge_by_asaas_id(db: Session, asaas_payment_id: str) -> Charge | None:
    """Busca cobranca pelo `payment.id` do Asaas (`pay_...`)."""
    stmt = select(Charge).where(Charge.asaas_payment_id == asaas_payment_id)
    return db.execute(stmt).scalar_one_or_none()


def ensure_charge(db: Session, dados: dict[str, Any]) -> Charge:
    """Devolve a cobranca do `asaas_payment_id`; cria com `dados` se ainda faltar.

    `ON CONFLICT (asaas_payment_id) DO NOTHING` permite que webhook e conciliacao
    criem a mesma cobranca em paralelo sem erro de unique.
    """
    existente = get_charge_by_asaas_id(db, str(dados["asaas_payment_id"]))
    if existente is not None:
        return existente
    stmt = (
        pg_insert(Charge)
        .values(dados)
        .on_conflict_do_nothing(index_elements=["asaas_payment_id"])
    )
    db.execute(stmt)
    cobranca = get_charge_by_asaas_id(db, str(dados["asaas_payment_id"]))
    if cobranca is None:
        raise RuntimeError("cobranca nao encontrada apos upsert")
    return cobranca


def get_charge(db: Session, charge_id: int) -> Charge | None:
    """Busca cobranca pelo id interno."""
    return db.get(Charge, charge_id)


def list_charges(db: Session, limit: int = 50, offset: int = 0) -> list[Charge]:
    """Lista cobrancas ordenadas pela mais recente."""
    stmt = select(Charge).order_by(Charge.id.desc()).limit(limit).offset(offset)
    return list(db.execute(stmt).scalars().all())


def update_charge_status(
    db: Session,
    charge: Charge,
    *,
    status: str,
    net_amount_cents: int | None = None,
) -> Charge:
    """Atualiza o status da cobranca e, se informado, o valor liquido em centavos."""
    charge.status = status
    if net_amount_cents is not None:
        charge.net_amount_cents = net_amount_cents
    db.flush()
    return charge


def insert_webhook_event(
    db: Session,
    *,
    event_id: str,
    event_type: str,
    payment_id: str | None,
    raw_payload: dict[str, Any],
) -> bool:
    """Insere o evento ignorando duplicata; devolve True se entrou, False se ja existia."""
    stmt = (
        pg_insert(WebhookEvent)
        .values(
            event_id=event_id,
            event_type=event_type,
            payment_id=payment_id,
            raw_payload=raw_payload,
        )
        .on_conflict_do_nothing(index_elements=["event_id"])
        .returning(WebhookEvent.id)
    )
    return db.execute(stmt).scalar_one_or_none() is not None


def get_webhook_event_by_event_id(db: Session, event_id: str) -> WebhookEvent | None:
    """Busca evento de webhook pelo `evt_...` do Asaas."""
    stmt = select(WebhookEvent).where(WebhookEvent.event_id == event_id)
    return db.execute(stmt).scalar_one_or_none()


def list_pending_webhook_events(
    db: Session, limit: int = 100, *, for_update: bool = False
) -> list[WebhookEvent]:
    """Lista eventos ainda nao processados (`processed_at IS NULL`), do mais antigo.

    Com `for_update=True` usa `FOR UPDATE SKIP LOCKED`: dois workers de conciliacao
    nao disputam o mesmo lote (o lock vale ate o commit/rollback do chamador).
    """
    stmt = (
        select(WebhookEvent)
        .where(WebhookEvent.processed_at.is_(None))
        .order_by(WebhookEvent.received_at, WebhookEvent.id)
        .limit(limit)
    )
    if for_update:
        stmt = stmt.with_for_update(skip_locked=True)
    return list(db.execute(stmt).scalars().all())


def mark_webhook_event_processed(
    db: Session, event: WebhookEvent, *, error: str | None = None
) -> WebhookEvent:
    """Marca o evento como processado; `error` guarda a falha, se houver (sem segredo)."""
    event.processed_at = datetime.now(timezone.utc)
    event.process_error = error
    db.flush()
    return event


def insert_ledger_entries(db: Session, entries: Sequence[dict[str, Any]]) -> int:
    """Insere lancamentos em lote ignorando duplicata; devolve quantas linhas entraram.

    Sem alvo no `ON CONFLICT`: cobre os dois unicos (`uq_ledger_entries_event_type_account`
    e o parcial `uq_ledger_charge_entry_account`), linha a linha, sem estourar 500.
    """
    if not entries:
        return 0
    stmt = (
        pg_insert(LedgerEntry)
        .values(list(entries))
        .on_conflict_do_nothing()
        .returning(LedgerEntry.id)
    )
    return len(db.execute(stmt).scalars().all())


def list_ledger_entry_types_by_charge(db: Session, charge_id: int) -> set[str]:
    """Tipos de `entry_type` ja registrados para a cobranca (ex.: `recognition`)."""
    stmt = select(LedgerEntry.entry_type).where(LedgerEntry.charge_id == charge_id).distinct()
    return set(db.execute(stmt).scalars().all())


def list_ledger_entries(db: Session, limit: int = 200) -> list[LedgerEntry]:
    """Lista lancamentos do mais antigo para o mais recente."""
    stmt = select(LedgerEntry).order_by(LedgerEntry.id.asc()).limit(limit)
    return list(db.execute(stmt).scalars().all())


def sum_ledger_by_event(db: Session, webhook_event_id: int) -> int:
    """Soma assinada dos lancamentos do evento: debito positivo, credito negativo.

    Para partidas dobradas o resultado DEVE ser 0.
    """
    assinado = case(
        (LedgerEntry.direction == "debit", LedgerEntry.amount_cents),
        else_=-LedgerEntry.amount_cents,
    )
    stmt = select(func.coalesce(func.sum(assinado), 0)).where(
        LedgerEntry.webhook_event_id == webhook_event_id
    )
    return int(db.execute(stmt).scalar_one())


def ledger_totals_by_account(db: Session) -> list[tuple[str, int, int]]:
    """Debitos e creditos por conta: lista de `(account, debit_cents, credit_cents)`."""
    debito = func.coalesce(
        func.sum(case((LedgerEntry.direction == "debit", LedgerEntry.amount_cents), else_=0)),
        0,
    )
    credito = func.coalesce(
        func.sum(case((LedgerEntry.direction == "credit", LedgerEntry.amount_cents), else_=0)),
        0,
    )
    stmt = (
        select(LedgerEntry.account, debito.label("debit_cents"), credito.label("credit_cents"))
        .group_by(LedgerEntry.account)
        .order_by(LedgerEntry.account)
    )
    return [
        (row.account, int(row.debit_cents), int(row.credit_cents)) for row in db.execute(stmt)
    ]


def insert_reconciliation_log(
    db: Session,
    *,
    checked_count: int,
    recovered_count: int,
    details: dict[str, Any] | None = None,
    finished_at: datetime | None = None,
) -> ReconciliationLog:
    """Registra uma execucao da conciliacao (sem commit)."""
    log = ReconciliationLog(
        checked_count=checked_count,
        recovered_count=recovered_count,
        details=details,
        finished_at=finished_at,
    )
    db.add(log)
    db.flush()
    return log
