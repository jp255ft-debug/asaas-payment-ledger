"""Rotas HTTP de cobrancas (Fase 4) e do ledger/conciliacao (Fase 6).

HTTP puro: valida entrada, chama servico e devolve resposta, sem SQL e sem regra de negocio.
"""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict

from app.core.database import SessionDep
from app.schemas.payment_schemas import ChargeCreate, ChargeCreatedResponse, ChargeResponse
from app.services import charge_service, payment_service, reconcile_service
from app.services.asaas_client import AsaasError

router = APIRouter(prefix="/charges", tags=["charges"])
ledger_router = APIRouter(tags=["ledger"])


def _http_do_asaas(exc: AsaasError) -> HTTPException:
    """Traduz `AsaasError` em resposta HTTP sem vazar segredo."""
    if exc.status_code in (400, 404):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": "Asaas recusou a cobranca", "errors": exc.errors},
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail={"message": "Falha ao comunicar com o Asaas Sandbox", "errors": exc.errors},
    )


@router.post("", response_model=ChargeCreatedResponse, status_code=status.HTTP_201_CREATED)
def create_charge(payload: ChargeCreate, db: SessionDep) -> ChargeCreatedResponse:
    """Cria cliente + cobranca Pix no Asaas, grava em `charges` e devolve o resultado."""
    try:
        resultado = charge_service.criar_cobranca(db, payload)
    except AsaasError as exc:
        raise _http_do_asaas(exc) from exc
    return ChargeCreatedResponse(
        **ChargeResponse.model_validate(resultado.charge).model_dump(),
        invoice_url=resultado.invoice_url,
        pix_qr_code=resultado.pix_qr_code,
    )


@router.get("", response_model=list[ChargeResponse])
def list_charges(
    db: SessionDep,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[ChargeResponse]:
    """Lista as cobrancas salvas localmente (mais recentes primeiro)."""
    cobrancas = charge_service.listar_cobrancas(db, limit=limit, offset=offset)
    return [ChargeResponse.model_validate(cobranca) for cobranca in cobrancas]


class LedgerEntryResponse(BaseModel):
    """Saida de um lancamento em `GET /ledger` (valores em centavos)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    webhook_event_id: int
    charge_id: int | None
    entry_type: str
    account: str
    direction: str
    amount_cents: int
    created_at: datetime


class AccountBalanceResponse(BaseModel):
    """Debitos, creditos e saldo de uma conta contabil (centavos)."""

    account: str
    debit_cents: int
    credit_cents: int
    balance_cents: int


class LedgerSummaryResponse(BaseModel):
    """Resumo global do ledger: `balance_cents` DEVE ser 0 (partidas dobradas)."""

    total_debit_cents: int
    total_credit_cents: int
    balance_cents: int
    by_account: list[AccountBalanceResponse]


class LedgerResponse(BaseModel):
    """Saida de `GET /ledger`: lancamentos (ate `limit`) + resumo global."""

    entries: list[LedgerEntryResponse]
    summary: LedgerSummaryResponse


class ReconcileResponse(BaseModel):
    """Saida de `POST /reconcile`: contadores, divergencias e id do log gravado."""

    checked_count: int
    recovered_count: int
    pending_processed: int
    pending_errors: int
    divergences: list[dict[str, Any]]
    log_id: int | None


@ledger_router.get("/ledger", response_model=LedgerResponse)
def get_ledger(db: SessionDep, limit: int = Query(default=200, ge=1, le=1000)) -> LedgerResponse:
    """Devolve os lancamentos contabeis e o resumo (deve fechar em 0)."""
    visao = payment_service.consultar_ledger(db, limit=limit)
    return LedgerResponse(
        entries=[LedgerEntryResponse.model_validate(item) for item in visao.entries],
        summary=LedgerSummaryResponse(
            total_debit_cents=visao.total_debit_cents,
            total_credit_cents=visao.total_credit_cents,
            balance_cents=visao.balance_cents,
            by_account=[
                AccountBalanceResponse(
                    account=conta,
                    debit_cents=debito,
                    credit_cents=credito,
                    balance_cents=debito - credito,
                )
                for conta, debito, credito in visao.by_account
            ],
        ),
    )


@ledger_router.post("/reconcile", response_model=ReconcileResponse)
def post_reconcile(db: SessionDep) -> ReconcileResponse:
    """Executa a conciliacao ativa (pendentes + pagamentos do Asaas) e devolve o resumo."""
    try:
        resultado = reconcile_service.run(db)
    except AsaasError as exc:
        raise _http_do_asaas(exc) from exc
    return ReconcileResponse(
        checked_count=resultado.checked_count,
        recovered_count=resultado.recovered_count,
        pending_processed=resultado.pending_processed,
        pending_errors=resultado.pending_errors,
        divergences=resultado.divergences,
        log_id=resultado.log_id,
    )
