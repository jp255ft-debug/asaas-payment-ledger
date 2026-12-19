"""Cliente HTTP SINCRONO do Asaas Sandbox (httpx).

Regras atendidas (`.clinerules/01-project-rules.md` + `docs/asaas-spec.md`):
- Base `https://api-sandbox.asaas.com/v3`; paths SEMPRE em ingles.
- Todo request leva `access_token` (apiKey, sem `Bearer`) e `User-Agent`.
- GET nunca envia body (o Asaas responde 403 se houver).
- JSON lido com `parse_float=Decimal`: nenhum `float` toca dinheiro.
- Erro nao-2xx vira `AsaasError` sem expor a API Key nem headers.
"""

import json
import logging
import re
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.schemas.payment_schemas import centavos_para_reais_str

logger = logging.getLogger(__name__)

LIMITE_MAXIMO_LISTAGEM = 100
_VALOR_REAIS_RE = re.compile(r"^-?\d+\.\d{2}$")


class AsaasError(Exception):
    """Erro de comunicacao/validacao com o Asaas; o texto nunca contem segredos."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        method: str = "",
        path: str = "",
        errors: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.method = method
        self.path = path
        self.errors = errors or []


def _extrair_erros(response: httpx.Response) -> list[dict[str, str]]:
    """Le `{"errors": [{"code", "description"}]}` do corpo de erro do Asaas."""
    try:
        dados = json.loads(response.text, parse_float=Decimal)
    except (ValueError, TypeError):
        return []
    erros = dados.get("errors") if isinstance(dados, dict) else None
    if not isinstance(erros, list):
        return []
    saida: list[dict[str, str]] = []
    for item in erros[:10]:
        if isinstance(item, dict):
            saida.append(
                {
                    "code": str(item.get("code", ""))[:64],
                    "description": str(item.get("description", ""))[:200],
                }
            )
    return saida


def _parse_json(texto: str) -> dict[str, Any]:
    """Converte o corpo JSON em dict com `Decimal` no lugar de `float`."""
    if not texto or not texto.strip():
        return {}
    dados = json.loads(texto, parse_float=Decimal)
    return dados if isinstance(dados, dict) else {"data": dados}


def _segmento(valor: str) -> str:
    """Escapa um id para uso seguro no path da URL."""
    if not valor:
        raise ValueError("Identificador do Asaas nao pode ser vazio.")
    return quote(valor, safe="")


def _json_pagamento(
    *,
    customer_id: str,
    value_reais: str,
    due_date: date,
    description: str | None,
    external_reference: str | None,
) -> bytes:
    """Monta o JSON de `POST /v3/payments` com `value` como numero literal (sem float)."""
    if not _VALOR_REAIS_RE.fullmatch(value_reais):
        raise ValueError("Valor em reais invalido para envio ao Asaas.")
    partes = [
        f'"customer": {json.dumps(customer_id)}',
        '"billingType": "PIX"',
        f'"value": {value_reais}',
        f'"dueDate": {json.dumps(due_date.isoformat())}',
    ]
    if description is not None:
        partes.append(f'"description": {json.dumps(description, ensure_ascii=False)}')
    if external_reference is not None:
        partes.append(
            f'"externalReference": {json.dumps(external_reference, ensure_ascii=False)}'
        )
    return ("{" + ", ".join(partes) + "}").encode("utf-8")


class AsaasClient:
    """Cliente sincrono do Asaas Sandbox com os 5 endpoints da spec."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = (base_url or settings.ASAAS_BASE_URL).rstrip("/")
        self._timeout = timeout
        self._transport = transport
        self._headers = {
            "access_token": settings.ASAAS_API_KEY,
            "User-Agent": settings.ASAAS_USER_AGENT,
            "Accept": "application/json",
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        content: bytes | None = None,
    ) -> dict[str, Any]:
        """Executa a chamada; GET nunca leva body e nao-2xx vira `AsaasError`."""
        metodo = method.upper()
        if metodo == "GET":
            json_body = None
            content = None
        headers = dict(self._headers)
        if json_body is not None or content is not None:
            headers["Content-Type"] = "application/json"
        try:
            with httpx.Client(
                base_url=self._base_url,
                headers=headers,
                timeout=self._timeout,
                transport=self._transport,
            ) as client:
                response = client.request(
                    metodo, path, params=params, json=json_body, content=content
                )
        except httpx.HTTPError as exc:
            logger.warning("Asaas %s %s falhou: %s", metodo, path, type(exc).__name__)
            raise AsaasError(
                f"Falha de rede ao chamar o Asaas ({metodo} {path}): {type(exc).__name__}",
                method=metodo,
                path=path,
            ) from exc
        if not response.is_success:
            erros = _extrair_erros(response)
            detalhe = "; ".join(f"{e['code']}: {e['description']}" for e in erros)[:300]
            logger.warning(
                "Asaas %s %s respondeu HTTP %s", metodo, path, response.status_code
            )
            raise AsaasError(
                f"Asaas {metodo} {path} -> HTTP {response.status_code}: "
                f"{detalhe or 'sem detalhes'}",
                status_code=response.status_code,
                method=metodo,
                path=path,
                errors=erros,
            )
        return _parse_json(response.text)

    def create_customer(
        self,
        *,
        name: str,
        cpf_cnpj: str,
        email: str | None = None,
        mobile_phone: str | None = None,
        external_reference: str | None = None,
    ) -> dict[str, Any]:
        """`POST /customers` -> cliente criado (`id` = `cus_...`)."""
        corpo: dict[str, Any] = {"name": name, "cpfCnpj": cpf_cnpj}
        if email is not None:
            corpo["email"] = email
        if mobile_phone is not None:
            corpo["mobilePhone"] = mobile_phone
        if external_reference is not None:
            corpo["externalReference"] = external_reference
        return self._request("POST", "/customers", json_body=corpo)

    def create_payment(
        self,
        *,
        customer_id: str,
        amount_cents: int,
        due_date: date,
        description: str | None = None,
        external_reference: str | None = None,
    ) -> dict[str, Any]:
        """`POST /payments` (PIX) -> cobranca criada (`id` = `pay_...`)."""
        conteudo = _json_pagamento(
            customer_id=customer_id,
            value_reais=centavos_para_reais_str(amount_cents),
            due_date=due_date,
            description=description,
            external_reference=external_reference,
        )
        return self._request("POST", "/payments", content=conteudo)

    def get_payment(self, payment_id: str) -> dict[str, Any]:
        """`GET /payments/{id}` -> cobranca atual no Asaas."""
        return self._request("GET", f"/payments/{_segmento(payment_id)}")

    def list_payments(
        self,
        *,
        status: str | None = None,
        limit: int = LIMITE_MAXIMO_LISTAGEM,
        offset: int = 0,
    ) -> dict[str, Any]:
        """`GET /payments` paginado (`limit` <= 100); `data`, `totalCount`, `hasMore`."""
        if not 1 <= limit <= LIMITE_MAXIMO_LISTAGEM:
            raise ValueError(f"limit deve estar entre 1 e {LIMITE_MAXIMO_LISTAGEM}.")
        if offset < 0:
            raise ValueError("offset nao pode ser negativo.")
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if status is not None:
            params["status"] = status
        return self._request("GET", "/payments", params=params)

    def get_pix_qr_code(self, payment_id: str) -> dict[str, Any]:
        """`GET /payments/{id}/pixQrCode` -> `encodedImage`, `payload`, `expirationDate`."""
        return self._request("GET", f"/payments/{_segmento(payment_id)}/pixQrCode")
