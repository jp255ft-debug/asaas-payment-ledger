"""Conversao de dinheiro e schemas Pydantic v2.

UNICA casa da conversao reais <-> centavos (regra 3 do `.clinerules`):
- nenhum `float` toca valor monetario;
- arredondamento financeiro `ROUND_HALF_UP`;
- `19.99` -> `1999` (nunca `int(float * 100)`, que daria `1998`).
"""

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

_CPF_CNPJ_RE = re.compile(r"^[\d.\-/\s]+$")
_DATA_HORA_ASAAS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def reais_para_centavos(valor: Decimal | str | int) -> int:
    """Converte reais em centavos (`int`) com arredondamento `ROUND_HALF_UP`.

    Aceita `Decimal`, `str` ou `int` (reais inteiros). `float` e `bool` levantam
    `TypeError`; texto invalido ou nao finito levanta `ValueError`.
    """
    if isinstance(valor, bool) or isinstance(valor, float):
        raise TypeError("Dinheiro nao aceita float/bool: use Decimal, str ou int.")
    if isinstance(valor, int):
        return valor * 100
    if not isinstance(valor, (Decimal, str)):
        raise TypeError("Dinheiro aceita apenas Decimal, str ou int.")

    bruto = valor.strip() if isinstance(valor, str) else str(valor)
    try:
        decimal_valor = Decimal(bruto)
    except InvalidOperation as exc:
        raise ValueError(f"Valor monetario invalido: {valor!r}") from exc
    if not decimal_valor.is_finite():
        raise ValueError(f"Valor monetario invalido: {valor!r}")

    return int((decimal_valor * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def centavos_para_reais_str(centavos: int) -> str:
    """Converte centavos (`int`) para texto decimal em reais: `1999` -> `"19.99"`."""
    if isinstance(centavos, bool) or not isinstance(centavos, int):
        raise TypeError("Centavos devem ser int; float e proibido.")
    return str((Decimal(centavos) / Decimal(100)).quantize(Decimal("0.01")))


# Inteiro estrito: recusa `1999.0`, `"1999"` e `True` no JSON de entrada.
CentsPositive = Annotated[int, Field(strict=True, gt=0)]


class CustomerInput(BaseModel):
    """Cliente do Asaas: nome + CPF (11 digitos) ou CNPJ (14 digitos)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    cpf_cnpj: str = Field(min_length=11, max_length=18)

    @field_validator("cpf_cnpj")
    @classmethod
    def _normalizar_documento(cls, valor: str) -> str:
        """Aceita pontuacao (. - /) e devolve somente os digitos."""
        if not _CPF_CNPJ_RE.fullmatch(valor):
            raise ValueError("cpf_cnpj deve conter apenas digitos e pontuacao . - /")
        digitos = re.sub(r"\D", "", valor)
        if len(digitos) not in (11, 14):
            raise ValueError("cpf_cnpj deve ter 11 digitos (CPF) ou 14 digitos (CNPJ)")
        return digitos


class ChargeCreate(BaseModel):
    """Entrada de `POST /charges`: cliente, valor em centavos inteiros e vencimento."""

    customer: CustomerInput
    amount_cents: CentsPositive
    description: str | None = Field(default=None, max_length=255)
    due_date: date
    external_reference: str | None = Field(default=None, max_length=255)


class ChargeResponse(BaseModel):
    """Saida HTTP de uma cobranca (valores em centavos)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    asaas_payment_id: str
    asaas_customer_id: str | None
    billing_type: str
    amount_cents: int
    net_amount_cents: int | None
    status: str
    due_date: date | None
    external_reference: str | None
    description: str | None
    created_at: datetime


class PixQrCodeResponse(BaseModel):
    """QR Code Pix devolvido pelo Asaas (nao persistido no banco).

    `payload` e o BR Code (Pix Copia e Cola); `txid` e extraido do BR Code por
    `app/services/pix_brcode.py` e so vem preenchido quando o CRC16 confere.
    """

    payload: str | None = None
    encoded_image: str | None = None
    expiration_date: str | None = None
    txid: str | None = None

    @field_validator("expiration_date", mode="before")
    @classmethod
    def _normalizar_expiracao(cls, valor: object) -> str | None:
        """Mantem so `YYYY-MM-DD HH:MM:SS` valido; qualquer outro formato vira None."""
        if not isinstance(valor, str) or not _DATA_HORA_ASAAS_RE.fullmatch(valor):
            return None
        try:
            datetime.strptime(valor, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
        return valor


class ChargeCreatedResponse(ChargeResponse):
    """Saida de `POST /charges`: cobranca salva + `invoice_url` + QR Code."""

    invoice_url: str | None = None
    pix_qr_code: PixQrCodeResponse | None = None
