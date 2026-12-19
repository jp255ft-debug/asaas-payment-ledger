"""Rotas HTTP de cobrancas (Fase 4): HTTP puro, sem SQL e sem regra de negocio."""

from fastapi import APIRouter, HTTPException, Query, status

from app.core.database import SessionDep
from app.schemas.payment_schemas import ChargeCreate, ChargeCreatedResponse, ChargeResponse
from app.services import charge_service
from app.services.asaas_client import AsaasError

router = APIRouter(prefix="/charges", tags=["charges"])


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
