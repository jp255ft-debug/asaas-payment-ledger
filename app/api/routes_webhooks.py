"""Rota HTTP do webhook do Asaas (Fase 5): HTTP puro, sem SQL e sem regra de negocio.

- Token: header `asaas-access-token` comparado com `ASAAS_WEBHOOK_TOKEN` em tempo
  constante (`hmac.compare_digest`); ausente ou divergente -> 401.
- Corpo: lido como bytes crus e parseado com `parse_float=Decimal`, para que nenhum
  `float` toque `payment.value`/`payment.netValue` (regra 3).
- Persistencia: delegada ao `webhook_service` (`UNIQUE(event_id)` + ON CONFLICT).
- Resposta: `200 OK` imediato, sem chamadas externas na requisicao.
"""

import hmac
import json
import logging
import re
from decimal import Decimal
from typing import Any, Literal

import anyio
from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.config import settings
from app.core.database import SessionDep
from app.services import payment_service, webhook_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["webhooks"])

_EVENT_ID_RE = re.compile(r"^evt_[A-Za-z0-9]+$")
_PAYMENT_ID_RE = re.compile(r"^pay_[A-Za-z0-9]+$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

# Somente eventos de cobranca listados em docs/asaas-spec.md (secao 3.3).
EventType = Literal[
    "PAYMENT_CREATED",
    "PAYMENT_CONFIRMED",
    "PAYMENT_RECEIVED",
    "PAYMENT_REFUNDED",
    "PAYMENT_DELETED",
    "PAYMENT_RESTORED",
    "PAYMENT_BANK_SLIP_VIEWED",
    "PAYMENT_CHECKOUT_VIEWED",
    "PAYMENT_DUNNING_REQUESTED",
    "PAYMENT_DUNNING_RECEIVED",
    "PAYMENT_CHARGEBACK_REQUESTED",
    "PAYMENT_CHARGEBACK_DISPUTE",
    "PAYMENT_AWAITING_CHARGEBACK_REVERSAL",
]


class WebhookPaymentIn(BaseModel):
    """Objeto `payment` do webhook (mesmos campos de `PaymentGetResponseDTO`)."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str = Field(min_length=5, max_length=64)
    status: str | None = Field(default=None, max_length=32)
    billing_type: str | None = Field(default=None, alias="billingType", max_length=32)
    value: Decimal | None = None
    net_value: Decimal | None = Field(default=None, alias="netValue")

    @field_validator("id")
    @classmethod
    def _validar_id(cls, valor: str) -> str:
        """Exige o formato `pay_...` documentado na spec."""
        if not _PAYMENT_ID_RE.fullmatch(valor):
            raise ValueError("payment.id deve seguir o formato pay_...")
        return valor


class AsaasWebhookIn(BaseModel):
    """Payload de webhook do Asaas (secao 3.1 de docs/asaas-spec.md)."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str = Field(min_length=5, max_length=64)
    event: EventType
    date_created: str | None = Field(default=None, alias="dateCreated")
    payment: WebhookPaymentIn | None = None

    @field_validator("id")
    @classmethod
    def _validar_event_id(cls, valor: str) -> str:
        """Exige o formato `evt_...` (chave de idempotencia)."""
        if not _EVENT_ID_RE.fullmatch(valor):
            raise ValueError("id deve seguir o formato evt_...")
        return valor

    @field_validator("date_created")
    @classmethod
    def _validar_data(cls, valor: str | None) -> str | None:
        """`dateCreated` no formato `YYYY-MM-DD HH:MM:SS` (sem `T`, sem timezone)."""
        if valor is not None and not _DATE_RE.fullmatch(valor):
            raise ValueError("dateCreated deve estar no formato YYYY-MM-DD HH:MM:SS")
        return valor


class WebhookAck(BaseModel):
    """Resposta 200 do webhook: `duplicate=true` quando o `evt_...` ja existia."""

    received: bool = True
    duplicate: bool = False


def _token_valido(recebido: str | None) -> bool:
    """Compara o header com `ASAAS_WEBHOOK_TOKEN` em tempo constante."""
    if not recebido:
        return False
    return hmac.compare_digest(
        recebido.encode("utf-8"), settings.ASAAS_WEBHOOK_TOKEN.encode("utf-8")
    )


def _parsear_corpo(raw: bytes) -> tuple[dict[str, Any], AsaasWebhookIn]:
    """Decodifica o corpo cru e valida o contrato do webhook sem gerar `float`."""
    try:
        dados = json.loads(raw.decode("utf-8"), parse_float=Decimal)
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="corpo de webhook nao e um JSON valido",
        ) from exc
    if not isinstance(dados, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="corpo de webhook deve ser um objeto JSON",
        )
    try:
        evento = AsaasWebhookIn.model_validate(dados)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "message": "payload de webhook fora do contrato do Asaas",
                "errors": [
                    {"loc": ".".join(str(parte) for parte in erro["loc"]), "msg": erro["msg"]}
                    for erro in exc.errors()
                ],
            },
        ) from exc
    return dados, evento


def _ler_corpo_cru(request: Request) -> bytes:
    """Le os bytes crus do corpo sem o parser JSON padrao do FastAPI.

    `Request.body()` e corrotina no Starlette; como a rota e `def` (o FastAPI a executa
    em thread do anyio), usamos a ponte sincrona `anyio.from_thread.run`, mantendo o
    projeto 100% sincrono. Sem parametro de corpo declarado, o FastAPI nao chama
    `request.json()`, entao nenhum `float` e criado para `payment.value`.
    """
    return anyio.from_thread.run(request.body)


@router.post("/webhooks/asaas", response_model=WebhookAck)
def receive_asaas_webhook(
    request: Request,
    db: SessionDep,
    asaas_access_token: str | None = Header(default=None, alias="asaas-access-token"),
) -> WebhookAck:
    """Recebe um webhook do Asaas, grava o evento bruto e responde 200 imediatamente."""
    if not _token_valido(asaas_access_token):
        logger.warning("webhook rejeitado: token ausente ou invalido")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="token de webhook ausente ou invalido",
        )
    dados, evento = _parsear_corpo(_ler_corpo_cru(request))
    resultado = webhook_service.receber_evento(
        db,
        event_id=evento.id,
        event_type=evento.event,
        payment_id=evento.payment.id if evento.payment else None,
        raw_payload=webhook_service.payload_para_jsonb(dados),
    )
    if resultado.inserted:
        # Ledger local (banco apenas, sem chamada externa); falha aqui deixa o evento
        # pendente para a conciliacao e nunca muda a resposta 200 do webhook.
        payment_service.processar_evento_recebido(db, event_id=evento.id)
    return WebhookAck(received=True, duplicate=not resultado.inserted)
