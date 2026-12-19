"""Regras puras do ledger (Fase 6): contas, `entry_type` e montagem das partidas.

Sem `Session` e sem SQL: funcoes puras que traduzem o objeto `payment` do payload
(strings do JSONB ou `Decimal`) em linhas de lancamento em centavos. Quem persiste
e transaciona e o `payment_service`.
"""

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.models.tables import (
    ENTRY_TYPE_RECOGNITION,
    ENTRY_TYPE_REFUND,
    ENTRY_TYPE_SETTLEMENT,
)
from app.schemas.payment_schemas import reais_para_centavos

ACCOUNT_RECEBIVEL = "asaas_receivable"
ACCOUNT_RECEITA = "revenue"
ACCOUNT_CAIXA = "cash_available"
ACCOUNT_TARIFA = "fee_expense"

EVENTO_CONFIRMED = "PAYMENT_CONFIRMED"
EVENTO_RECEIVED = "PAYMENT_RECEIVED"
EVENTO_REFUNDED = "PAYMENT_REFUNDED"
EVENTOS_COM_LANCAMENTO = (EVENTO_CONFIRMED, EVENTO_RECEIVED, EVENTO_REFUNDED)


@dataclass(frozen=True)
class PagamentoInfo:
    """Objeto `payment` do payload interpretado (valores em centavos)."""

    payment_id: str
    total_cents: int
    liquido_cents: int | None
    billing_type: str
    status: str
    customer_id: str | None
    due_date: date | None


def centavos_de(pagamento: dict[str, Any], campo: str) -> int | None:
    """Converte campo monetario do payload em centavos; None se ausente/invalido."""
    valor = pagamento.get(campo)
    if valor is None:
        return None
    try:
        return reais_para_centavos(valor)
    except (TypeError, ValueError):
        return None


def _data_iso(valor: Any) -> date | None:
    """Converte `dueDate` (`YYYY-MM-DD`) em `date`; None se ausente/invalido."""
    if isinstance(valor, str):
        try:
            return date.fromisoformat(valor[:10])
        except ValueError:
            return None
    return None


def interpretar_payload(
    raw_payload: Any, payment_id_fallback: str | None
) -> tuple[PagamentoInfo | None, str | None]:
    """Valida o `payment` do payload bruto: devolve `(info, None)` ou `(None, motivo)`."""
    bruto = raw_payload if isinstance(raw_payload, dict) else {}
    pagamento = bruto.get("payment")
    if not isinstance(pagamento, dict):
        return None, "payload sem objeto payment"
    payment_id = str(pagamento.get("id") or payment_id_fallback or "")
    if not payment_id:
        return None, "payment.id ausente no payload"
    total = centavos_de(pagamento, "value")
    if total is None or total <= 0:
        return None, "payment.value ausente ou invalido"
    cliente = pagamento.get("customer")
    return (
        PagamentoInfo(
            payment_id=payment_id,
            total_cents=total,
            liquido_cents=centavos_de(pagamento, "netValue"),
            billing_type=str(pagamento.get("billingType") or "UNDEFINED")[:32],
            status=str(pagamento.get("status") or "PENDING")[:32],
            customer_id=cliente if isinstance(cliente, str) else None,
            due_date=_data_iso(pagamento.get("dueDate")),
        ),
        None,
    )


def montar_linhas(
    webhook_event_id: int,
    charge_id: int,
    entry_type: str,
    linhas: list[tuple[str, str, int]],
) -> list[dict[str, Any]]:
    """Monta as linhas de lancamento; valores <= 0 sao omitidos (CHECK amount_cents > 0)."""
    return [
        {
            "webhook_event_id": webhook_event_id,
            "charge_id": charge_id,
            "entry_type": entry_type,
            "account": account,
            "direction": direction,
            "amount_cents": centavos,
        }
        for account, direction, centavos in linhas
        if centavos > 0
    ]


def par_reconhecimento(
    webhook_event_id: int, charge_id: int, total_cents: int
) -> list[dict[str, Any]]:
    """`PAYMENT_CONFIRMED`: D `asaas_receivable` A / C `revenue` A (soma 0)."""
    return montar_linhas(
        webhook_event_id,
        charge_id,
        ENTRY_TYPE_RECOGNITION,
        [(ACCOUNT_RECEBIVEL, "debit", total_cents), (ACCOUNT_RECEITA, "credit", total_cents)],
    )


def par_liquidacao(
    webhook_event_id: int, charge_id: int, total_cents: int, liquido_cents: int
) -> list[dict[str, Any]]:
    """`PAYMENT_RECEIVED`: caixa (D N), tarifa (D A-N) e recebivel (C A); soma 0."""
    return montar_linhas(
        webhook_event_id,
        charge_id,
        ENTRY_TYPE_SETTLEMENT,
        [
            (ACCOUNT_CAIXA, "debit", liquido_cents),
            (ACCOUNT_TARIFA, "debit", total_cents - liquido_cents),
            (ACCOUNT_RECEBIVEL, "credit", total_cents),
        ],
    )


def par_estorno(
    webhook_event_id: int, charge_id: int, total_cents: int, *, liquidado: bool
) -> list[dict[str, Any]]:
    """`PAYMENT_REFUNDED`: D `revenue` A / C `cash_available` A (ou C `asaas_receivable` A)."""
    credito = ACCOUNT_CAIXA if liquidado else ACCOUNT_RECEBIVEL
    return montar_linhas(
        webhook_event_id,
        charge_id,
        ENTRY_TYPE_REFUND,
        [(ACCOUNT_RECEITA, "debit", total_cents), (credito, "credit", total_cents)],
    )
