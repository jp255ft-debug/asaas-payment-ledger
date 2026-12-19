"""Regras de negocio do recebimento de webhooks do Asaas (Fase 5).

Orquestra a persistencia idempotente do evento bruto:
- grava em `webhook_events` via `payment_repo.insert_webhook_event` (unico modulo
  autorizado a usar `Session`/SQL);
- usa a trava `UNIQUE(event_id)` com `ON CONFLICT DO NOTHING`: duplicata nao e erro;
- faz `commit()` aqui (o repositorio nao commita); em falha, `rollback()` e propaga
  a excecao, pois o Asaas reenvia (entrega at-least-once);
- nao faz chamada externa: a rota responde `200 OK` rapido e o processamento
  contabil (Fase 6) e acionado pelo chamador via `payment_service`.
"""

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.repositories import payment_repo

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WebhookReceiveResult:
    """Resultado do recebimento: `inserted=False` significa duplicata ignorada."""

    event_id: str
    inserted: bool


def payload_para_jsonb(valor: Any) -> Any:
    """Prepara o payload bruto para a coluna JSONB sem deixar nenhum `float`.

    O corpo e parseado com `json.loads(..., parse_float=Decimal)`; aqui cada
    `Decimal` vira string com os digitos exatos (`"19.99"`), pois o serializer
    JSONB usa `json.dumps` (que nao aceita `Decimal`) e `float` e proibido em
    dinheiro. A Fase 6 converte com `reais_para_centavos` (aceita `str`).
    """
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, dict):
        return {chave: payload_para_jsonb(item) for chave, item in valor.items()}
    if isinstance(valor, list):
        return [payload_para_jsonb(item) for item in valor]
    return valor


def receber_evento(
    db: Session,
    *,
    event_id: str,
    event_type: str,
    payment_id: str | None,
    raw_payload: dict[str, Any],
) -> WebhookReceiveResult:
    """Persiste o evento de forma idempotente e informa se inseriu ou era duplicata."""
    try:
        inserido = payment_repo.insert_webhook_event(
            db,
            event_id=event_id,
            event_type=event_type,
            payment_id=payment_id,
            raw_payload=raw_payload,
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error(
            "falha ao gravar webhook event_id=%s (%s)", event_id, type(exc).__name__
        )
        raise
    if inserido:
        logger.info(
            "webhook gravado: event_id=%s event=%s payment_id=%s",
            event_id,
            event_type,
            payment_id,
        )
    else:
        logger.info("webhook duplicado ignorado: event_id=%s", event_id)
    return WebhookReceiveResult(event_id=event_id, inserted=inserido)
