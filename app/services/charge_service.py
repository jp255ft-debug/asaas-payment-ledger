"""Regras de negocio da cobranca Pix (Fase 4).

Orquestra o cliente Asaas, converte dinheiro via `payment_schemas` e persiste
atraves do `payment_repo`. O commit da unidade de trabalho e feito AQUI
(o repositorio apenas faz flush).
"""

import logging
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from app.models.tables import Charge
from app.repositories import payment_repo
from app.schemas.payment_schemas import (
    ChargeCreate,
    PixQrCodeResponse,
    reais_para_centavos,
)
from app.services.asaas_client import AsaasClient, AsaasError
from app.services.pix_brcode import interpretar_brcode

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChargeResult:
    """Cobranca persistida + dados que nao vao para o banco (invoice_url, QR)."""

    charge: Charge
    invoice_url: str | None
    pix_qr_code: PixQrCodeResponse | None


def _data_ou_padrao(valor: str | None, padrao: date) -> date:
    """Converte `dueDate` (`YYYY-MM-DD`) do Asaas; cai no padrao se ausente/invalido."""
    if not valor:
        return padrao
    try:
        return date.fromisoformat(valor)
    except ValueError:
        return padrao


def _buscar_qr_code(client: AsaasClient, payment_id: str) -> PixQrCodeResponse | None:
    """Busca o QR Code Pix; indisponibilidade (ex.: 404 sem chave) nao quebra a cobranca."""
    try:
        dados = client.get_pix_qr_code(payment_id)
    except AsaasError as exc:
        logger.warning(
            "QR Code Pix indisponivel para %s: HTTP %s", payment_id, exc.status_code
        )
        return None
    payload = dados.get("payload")
    brcode = interpretar_brcode(payload)
    if not brcode.valido:
        logger.warning(
            "BR Code do QR Code invalido para %s: %s",
            payment_id,
            "; ".join(brcode.erros),
        )
    return PixQrCodeResponse(
        payload=payload,
        encoded_image=dados.get("encodedImage"),
        expiration_date=dados.get("expirationDate"),
        txid=brcode.txid,
    )


def criar_cobranca(
    db: Session, payload: ChargeCreate, *, client: AsaasClient | None = None
) -> ChargeResult:
    """Cria cliente e cobranca Pix no Asaas, grava em `charges` e faz commit."""
    cliente_asaas = client or AsaasClient()
    cliente = cliente_asaas.create_customer(
        name=payload.customer.name,
        cpf_cnpj=payload.customer.cpf_cnpj,
        external_reference=payload.customer.cpf_cnpj,
    )
    try:
        pagamento = cliente_asaas.create_payment(
            customer_id=str(cliente["id"]),
            amount_cents=payload.amount_cents,
            due_date=payload.due_date,
            description=payload.description,
            external_reference=payload.external_reference,
        )
        valor_asaas = reais_para_centavos(pagamento["value"])
        if valor_asaas != payload.amount_cents:
            logger.warning(
                "Valor divergente no Asaas (payment=%s): pedido=%s centavos, Asaas=%s centavos",
                pagamento.get("id"),
                payload.amount_cents,
                valor_asaas,
            )
        pix = _buscar_qr_code(cliente_asaas, str(pagamento["id"]))
        charge = payment_repo.create_charge(
            db,
            asaas_payment_id=str(pagamento["id"]),
            asaas_customer_id=str(cliente["id"]),
            billing_type=str(pagamento.get("billingType") or "PIX"),
            amount_cents=valor_asaas,
            status=str(pagamento["status"]),
            due_date=_data_ou_padrao(pagamento.get("dueDate"), payload.due_date),
            external_reference=pagamento.get("externalReference")
            or payload.external_reference,
            description=payload.description,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return ChargeResult(
        charge=charge,
        invoice_url=pagamento.get("invoiceUrl"),
        pix_qr_code=pix,
    )


def listar_cobrancas(db: Session, *, limit: int = 50, offset: int = 0) -> list[Charge]:
    """Lista as cobrancas salvas localmente, da mais recente para a mais antiga."""
    return payment_repo.list_charges(db, limit=limit, offset=offset)
