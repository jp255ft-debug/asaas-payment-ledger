"""Modelos ORM das 4 tabelas do ledger (SQLAlchemy 2.x, sincrono).

Convencoes:
- Dinheiro e SEMPRE `BigInteger` em centavos (`*_cents`); nunca float/Numeric.
- Tabelas, colunas e constraints em ingles; docstrings em pt-BR.
- `ledger_entries` e imutavel: o repositorio nao expoe update/delete e os
  listeners no fim do arquivo bloqueiam alteracao/exclusao via ORM.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

# `entry_type` de ciclo unico: no maximo 1 reconhecimento, 1 liquidacao e 1 estorno
# por cobranca, venham de webhook real ou de evento sintetico `reconcile_...`.
ENTRY_TYPE_RECOGNITION = "recognition"
ENTRY_TYPE_SETTLEMENT = "settlement"
ENTRY_TYPE_REFUND = "refund"
SINGLE_CYCLE_ENTRY_TYPES: tuple[str, ...] = (
    ENTRY_TYPE_RECOGNITION,
    ENTRY_TYPE_SETTLEMENT,
    ENTRY_TYPE_REFUND,
)
# Clausula WHERE do indice parcial, compartilhada com `init_db` (DDL idempotente).
LEDGER_SINGLE_CYCLE_WHERE = "entry_type IN (" + ", ".join(
    f"'{entry_type}'" for entry_type in SINGLE_CYCLE_ENTRY_TYPES
) + ")"


class Charge(Base):
    """Cobranca Pix criada no Asaas e espelhada localmente."""

    __tablename__ = "charges"
    __table_args__ = (
        UniqueConstraint("asaas_payment_id", name="uq_charges_asaas_payment_id"),
        CheckConstraint("amount_cents > 0", name="ck_charges_amount_cents_positive"),
        CheckConstraint(
            "net_amount_cents IS NULL OR net_amount_cents >= 0",
            name="ck_charges_net_amount_cents_non_negative",
        ),
        Index("ix_charges_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asaas_payment_id: Mapped[str] = mapped_column(String(64), nullable=False)
    asaas_customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    billing_type: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    net_amount_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="PENDING")
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    external_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"<Charge id={self.id} asaas_payment_id={self.asaas_payment_id} "
            f"status={self.status} amount_cents={self.amount_cents}>"
        )


class WebhookEvent(Base):
    """Evento de webhook recebido do Asaas; `event_id` e a trava de idempotencia."""

    __tablename__ = "webhook_events"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_webhook_events_event_id"),
        Index("ix_webhook_events_payment_id", "payment_id"),
        Index("ix_webhook_events_processed_at", "processed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payment_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    process_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<WebhookEvent id={self.id} event_id={self.event_id} "
            f"event_type={self.event_type} processed_at={self.processed_at}>"
        )


class LedgerEntry(Base):
    """Lancamento contabil de partidas dobradas (append-only, em centavos)."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        UniqueConstraint(
            "webhook_event_id",
            "entry_type",
            "account",
            name="uq_ledger_entries_event_type_account",
        ),
        CheckConstraint("direction IN ('debit', 'credit')", name="ck_ledger_entries_direction_valid"),
        CheckConstraint("amount_cents > 0", name="ck_ledger_entries_amount_cents_positive"),
        Index("ix_ledger_entries_charge_id", "charge_id"),
        Index(
            "uq_ledger_charge_entry_account",
            "charge_id",
            "entry_type",
            "account",
            unique=True,
            postgresql_where=text(LEDGER_SINGLE_CYCLE_WHERE),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    webhook_event_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "webhook_events.id",
            ondelete="RESTRICT",
            name="fk_ledger_entries_webhook_event_id",
        ),
        nullable=False,
    )
    charge_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("charges.id", ondelete="RESTRICT", name="fk_ledger_entries_charge_id"),
        nullable=True,
    )
    entry_type: Mapped[str] = mapped_column(String(64), nullable=False)
    account: Mapped[str] = mapped_column(String(64), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"<LedgerEntry id={self.id} event={self.webhook_event_id} "
            f"{self.direction} {self.account} {self.amount_cents}>"
        )


class ReconciliationLog(Base):
    """Resultado de cada execucao da conciliacao ativa (Fase 6)."""

    __tablename__ = "reconciliation_logs"
    __table_args__ = (Index("ix_reconciliation_logs_started_at", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    recovered_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


@event.listens_for(LedgerEntry, "before_update")
def _bloquear_update(_mapper: object, _connection: object, _target: object) -> None:
    """Impede UPDATE em lancamento contabil, mesmo via ORM."""
    raise RuntimeError("ledger_entries e imutavel: corrija com lancamento compensatorio novo.")


@event.listens_for(LedgerEntry, "before_delete")
def _bloquear_delete(_mapper: object, _connection: object, _target: object) -> None:
    """Impede DELETE em lancamento contabil, mesmo via ORM."""
    raise RuntimeError("ledger_entries e imutavel: nao e permitido apagar lancamentos.")
