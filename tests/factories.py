"""Helpers puros da suite de testes: payloads, JSON com `Decimal`, consultas de verificado.

Sem fixtures aqui; tudo que e infraestrutura (engine, sessao, `TestClient`, bloqueio
de rede) mora em `tests/conftest.py`. Importado pelos testes via `import factories`
(pytest adiciona `tests/` ao `sys.path` com `pythonpath = ["."]`).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.pix_brcode import crc16_ccitt

BASE_ASAAS = "https://api-sandbox.asaas.com/v3"
TOKEN_WEBHOOK = settings.ASAAS_WEBHOOK_TOKEN
TABELAS_PERMITIDAS = frozenset(
    {"charges", "webhook_events", "ledger_entries", "reconciliation_logs"}
)

# Exemplos oficiais do Manual de Padroes para Iniciacao do Pix v2.11.0 (BCB):
# QR estatico na p. 14 (CRC 1D3D) e QR dinamico na p. 29 (CRC 64E4).
BRCODE_ESTATICO_MANUAL = (
    "00020126580014br.gov.bcb.pix0136123e4567-e12b-12d1-a456-426655440000"
    "5204000053039865802BR5913Fulano de Tal6008BRASILIA62070503***63041D3D"
)
BRCODE_DINAMICO_MANUAL = (
    "00020101021226700014br.gov.bcb.pix2548pix.example.com/8b3da2f39a4140d1a91abd93113bd441"
    "5204000053039865802BR5913Fulano de Tal6008BRASILIA62070503***630464E4"
)


def json_com_decimais(dados: Any) -> bytes:
    """Serializa JSON com `Decimal` como numero literal (`{"value": 19.99}`).

    Nenhum `float` e criado em Python: o `Decimal` vira um marcador textual que e
    trocado pelo numero exato depois do `json.dumps`.
    """
    sentinelas: dict[str, str] = {}

    def _trocar(valor: Any) -> Any:
        if isinstance(valor, Decimal):
            chave = f"__decimal_{len(sentinelas)}__"
            sentinelas[chave] = str(valor)
            return chave
        raise TypeError(f"tipo nao serializavel: {type(valor).__name__}")

    texto = json.dumps(dados, default=_trocar)
    for chave, numero in sentinelas.items():
        texto = texto.replace(f'"{chave}"', numero)
    return texto.encode("utf-8")


def payload_webhook(
    *,
    event: str = "PAYMENT_RECEIVED",
    event_id: str = "evt_teste0001",
    payment_id: str = "pay_teste0001",
    value: Decimal = Decimal("19.99"),
    net_value: Decimal | None = Decimal("18.89"),
    status: str = "RECEIVED",
    billing_type: str = "PIX",
    customer: str = "cus_teste0001",
    date_created: str = "2026-12-19 10:00:00",
) -> dict[str, Any]:
    """Monta um payload de webhook no contrato de `docs/asaas-spec.md` (secao 3.1)."""
    pagamento: dict[str, Any] = {
        "id": payment_id,
        "status": status,
        "billingType": billing_type,
        "value": value,
        "customer": customer,
        "dueDate": "2026-12-31",
    }
    if net_value is not None:
        pagamento["netValue"] = net_value
    return {
        "id": event_id,
        "event": event,
        "dateCreated": date_created,
        "payment": pagamento,
    }


def resposta_listagem(
    pagamentos: list[dict[str, Any]], *, has_more: bool = False, offset: int = 0
) -> httpx.Response:
    """Resposta mockada de `GET /v3/payments` (padrao `data`/`totalCount`/`hasMore`)."""
    corpo = {
        "data": pagamentos,
        "totalCount": len(pagamentos),
        "limit": 100,
        "offset": offset,
        "hasMore": has_more,
    }
    return httpx.Response(
        200,
        content=json_com_decimais(corpo),
        headers={"Content-Type": "application/json"},
    )


def contar(db: Session, tabela: str) -> int:
    """Conta linhas de uma tabela conhecida do projeto (nome sempre literal do teste)."""
    if tabela not in TABELAS_PERMITIDAS:
        raise ValueError(f"tabela fora da lista permitida: {tabela}")
    return int(db.execute(text(f"SELECT count(*) FROM {tabela}")).scalar_one())


def linhas_do_ledger(db: Session) -> list[tuple[str, str, str, int]]:
    """Lancamentos em ordem de id: `(entry_type, account, direction, amount_cents)`."""
    resultado = db.execute(
        text(
            "SELECT entry_type, account, direction, amount_cents "
            "FROM ledger_entries ORDER BY id"
        )
    ).all()
    return [tuple(linha) for linha in resultado]


def somas_por_evento(db: Session) -> dict[str, int]:
    """Soma assinada (debito +, credito -) de cada `webhook_event`; deve ser 0."""
    resultado = db.execute(
        text(
            "SELECT w.event_id, COALESCE(SUM(CASE WHEN l.direction = 'debit' "
            "THEN l.amount_cents ELSE -l.amount_cents END), 0) "
            "FROM webhook_events w LEFT JOIN ledger_entries l "
            "ON l.webhook_event_id = w.id GROUP BY w.event_id"
        )
    ).all()
    return {linha[0]: int(linha[1]) for linha in resultado}


def _tlv(campo: str, valor: str) -> str:
    """Campo TLV do BR Code: id (2 digitos) + tamanho (2 digitos) + valor."""
    return f"{campo}{len(valor):02d}{valor}"


def montar_brcode(
    *,
    chave: str | None = "123e4567-e12b-12d1-a456-426655440000",
    url: str | None = None,
    txid: str = "***",
    moeda: str = "986",
    pais: str = "BR",
    gui: str = "br.gov.bcb.pix",
    valor: str | None = None,
) -> str:
    """Monta um BR Code EMV com CRC16 real para os testes do parser `pix_brcode`.

    `url` presente gera QR dinamico (26-25) e omite a chave; sem `url`, vai a
    chave em 26-01 (QR estatico). O CRC16 usa o mesmo `crc16_ccitt` de producao;
    a confianca no algoritmo vem dos vetores oficiais do manual em
    `tests/test_pix_brcode.py`.
    """
    conta = _tlv("00", gui)
    if url is not None:
        conta += _tlv("25", url)
    elif chave is not None:
        conta += _tlv("01", chave)
    campos = [_tlv("00", "01"), _tlv("26", conta), _tlv("53", moeda)]
    if valor is not None:
        campos.append(_tlv("54", valor))
    campos += [
        _tlv("58", pais),
        _tlv("59", "Fulano de Tal"),
        _tlv("60", "BRASILIA"),
        _tlv("62", _tlv("05", txid)),
    ]
    corpo = "".join(campos) + "6304"
    return corpo + crc16_ccitt(corpo)
