"""Simulador local de webhook do Asaas (Fase 5).

Dispara payloads realistas (`id` evt_..., `event`, `dateCreated`, `payment`) contra
`POST http://localhost:8000/webhooks/asaas` usando `httpx` sincrono e
`ThreadPoolExecutor`: com `--times N` (alias `--count N`) manda N copias identicas
do mesmo `evt_...` em paralelo para exercitar a trava `UNIQUE(event_id)`.

Sem segredos na saida: o token padrao vem de `app.core.config.settings` e nunca e
impresso. Os valores monetarios entram no JSON como literais numericos exatos
(`--value`/`--net-value` validados por regex), sem `float` em Python.
"""

import argparse
import logging
import re
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import httpx

_RAIZ = Path(__file__).resolve().parents[1]
if str(_RAIZ) not in sys.path:
    sys.path.insert(0, str(_RAIZ))

from app.core.config import settings  # noqa: E402

logger = logging.getLogger("simulate_webhook")

_MONETARIO_RE = re.compile(r"^\d+\.\d{2}$")
_PAYMENT_ID_RE = re.compile(r"^pay_[A-Za-z0-9]+$")
_EVENT_ID_RE = re.compile(r"^evt_[A-Za-z0-9]+$")

_EVENTOS = (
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
)
_STATUS_POR_EVENTO = {
    "PAYMENT_RECEIVED": "RECEIVED",
    "PAYMENT_CONFIRMED": "CONFIRMED",
    "PAYMENT_REFUNDED": "REFUNDED",
}


def _validar_monetario(nome: str, valor: str) -> str:
    """Valida o literal monetario (`19.99`) sem converter para `float`."""
    try:
        numero = Decimal(valor)
    except InvalidOperation as exc:
        raise ValueError(f"{nome} deve ser decimal com ponto, ex.: 19.99") from exc
    if not _MONETARIO_RE.fullmatch(valor) or not numero.is_finite():
        raise ValueError(f"{nome} deve seguir o formato 00.00, ex.: 19.99")
    return valor


def montar_payload(
    *, event_id: str, event: str, payment_id: str, value: str, net_value: str
) -> str:
    """Monta o JSON do webhook (spec 3.1) com literais numericos exatos."""
    status_pagamento = _STATUS_POR_EVENTO.get(event, "PENDING")
    date_created = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return (
        "{"
        f'"id": "{event_id}", '
        f'"event": "{event}", '
        f'"dateCreated": "{date_created}", '
        '"payment": {'
        f'"id": "{payment_id}", '
        f'"status": "{status_pagamento}", '
        f'"value": {value}, '
        f'"netValue": {net_value}, '
        '"billingType": "PIX"'
        "}"
        "}"
    )


def _disparar(
    client: httpx.Client, url: str, token: str, corpo: str
) -> tuple[int | None, str]:
    """Faz um POST do webhook; devolve (codigo HTTP ou None, resumo do erro)."""
    try:
        resposta = client.post(
            url,
            content=corpo.encode("utf-8"),
            headers={"Content-Type": "application/json", "asaas-access-token": token},
        )
    except httpx.HTTPError as exc:
        return None, type(exc).__name__
    return resposta.status_code, resposta.text[:200]


def _parse_args(argv: list[str] | None) -> tuple[argparse.ArgumentParser, argparse.Namespace]:
    """Le os argumentos da CLI (`--times` e `--count` sao equivalentes)."""
    parser = argparse.ArgumentParser(
        description="Dispara webhooks simulados do Asaas contra a API local."
    )
    parser.add_argument(
        "--url", default="http://localhost:8000/webhooks/asaas", help="URL do webhook"
    )
    parser.add_argument(
        "--token",
        default=settings.ASAAS_WEBHOOK_TOKEN,
        help="valor do header asaas-access-token (padrao: ASAAS_WEBHOOK_TOKEN)",
    )
    parser.add_argument(
        "--times",
        "--count",
        dest="times",
        type=int,
        default=1,
        help="quantidade de disparos em paralelo com o mesmo event-id (padrao: 1)",
    )
    parser.add_argument(
        "--event-id",
        dest="event_id",
        default=None,
        help="id evt_...; se omitido, gera evt_sim<uuid> (igual para todos os disparos)",
    )
    parser.add_argument(
        "--event", choices=_EVENTOS, default="PAYMENT_RECEIVED", help="nome do evento"
    )
    parser.add_argument(
        "--payment-id", dest="payment_id", default="pay_080225913252", help="pay_... afetado"
    )
    parser.add_argument("--value", default="19.99", help="payment.value como literal")
    parser.add_argument(
        "--net-value", dest="net_value", default="18.89", help="payment.netValue como literal"
    )
    parser.add_argument(
        "--timeout", type=float, default=10.0, help="timeout de cada POST em segundos"
    )
    return parser, parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Executa os disparos e devolve 0 se todos responderam HTTP 200; 1 caso contrario."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser, args = _parse_args(argv)
    if args.times < 1:
        parser.error("--times deve ser >= 1")
    event_id = args.event_id or f"evt_sim{uuid.uuid4().hex}"
    if not _EVENT_ID_RE.fullmatch(event_id):
        parser.error("--event-id deve seguir o formato evt_...")
    if not _PAYMENT_ID_RE.fullmatch(args.payment_id):
        parser.error("--payment-id deve seguir o formato pay_...")
    try:
        value = _validar_monetario("--value", args.value)
        net_value = _validar_monetario("--net-value", args.net_value)
    except ValueError as exc:
        parser.error(str(exc))

    corpo = montar_payload(
        event_id=event_id,
        event=args.event,
        payment_id=args.payment_id,
        value=value,
        net_value=net_value,
    )
    logger.info(
        "disparando %s x POST %s (event_id=%s event=%s payment_id=%s)",
        args.times,
        args.url,
        event_id,
        args.event,
        args.payment_id,
    )
    limites = httpx.Limits(max_connections=args.times, max_keepalive_connections=args.times)
    codigos: list[int | None] = []
    with httpx.Client(timeout=args.timeout, limits=limites) as client:
        with ThreadPoolExecutor(max_workers=args.times) as executor:
            futuros = {
                executor.submit(_disparar, client, args.url, args.token, corpo): indice
                for indice in range(1, args.times + 1)
            }
            for futuro in as_completed(futuros):
                indice = futuros[futuro]
                codigo, detalhe = futuro.result()
                codigos.append(codigo)
                logger.info(
                    "disparo %s/%s -> HTTP %s %s", indice, args.times, codigo, detalhe
                )
    ok = sum(1 for codigo in codigos if codigo == 200)
    logger.info(
        "resumo: %s disparos, %s HTTP 200, %s falhas", args.times, ok, args.times - ok
    )
    return 0 if ok == args.times else 1


if __name__ == "__main__":
    sys.exit(main())
