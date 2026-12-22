"""Cenario 1 — dinheiro e contrato: float proibido, Decimal exato e `POST /charges`."""

from decimal import Decimal

import httpx
import pytest

from app.core.config import settings
from app.schemas.payment_schemas import (
    PixQrCodeResponse,
    centavos_para_reais_str,
    reais_para_centavos,
)
from factories import (
    BASE_ASAAS,
    BRCODE_DINAMICO_MANUAL,
    contar,
    json_com_decimais,
    montar_brcode,
)

CABECALHO_JSON = {"Content-Type": "application/json"}


def _corpo_carga(amount_cents_literal: str) -> bytes:
    """Corpo cru de `POST /charges` com o literal exato de `amount_cents` (sem float Python)."""
    return (
        '{"customer": {"name": "Cliente Demo", "cpf_cnpj": "12345678901"}, '
        f'"amount_cents": {amount_cents_literal}, "due_date": "2026-12-31"}}'
    ).encode("utf-8")


@pytest.mark.parametrize("literal", ["1999.5", "1999.0", '"1999"', "1e3", "true"])
def test_post_charges_rejeita_valor_nao_inteiro(
    client, http_falso, db_session, literal: str
) -> None:
    """`amount_cents` e inteiro estrito: float, texto e bool viram 422 antes do Asaas."""
    resposta = client.post("/charges", content=_corpo_carga(literal), headers=CABECALHO_JSON)
    assert resposta.status_code == 422
    assert not [c for c in http_falso.calls if "asaas" in str(c.request.url)]
    assert contar(db_session, "charges") == 0


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("19.99", 1999),
        (Decimal("19.99"), 1999),
        ("19.995", 2000),
        ("0.005", 1),
        ("0.29", 29),
        ("1234567.89", 123456789),
    ],
)
def test_conversao_reais_para_centavos_exata(entrada, esperado: int) -> None:
    """`19.99` vira `1999`; arredondamento financeiro `ROUND_HALF_UP`."""
    assert reais_para_centavos(entrada) == esperado


def test_float_e_proibido_em_dinheiro() -> None:
    """Teste negativo explicito: `19.99` como float TEM de ser recusado (regra 3)."""
    with pytest.raises(TypeError):
        reais_para_centavos(19.99)
    with pytest.raises(TypeError):
        centavos_para_reais_str(19.99)
    assert centavos_para_reais_str(1999) == "19.99"


def _mock_asaas_pix(http_falso, payload: str):
    """Mocka `customers` + `payments` + `pixQrCode`; devolve as rotas cliente/pagamento."""
    rota_cliente = http_falso.post(f"{BASE_ASAAS}/customers").mock(
        return_value=httpx.Response(200, json={"id": "cus_demo0001", "name": "Cliente Demo"})
    )
    rota_pagamento = http_falso.post(f"{BASE_ASAAS}/payments").mock(
        return_value=httpx.Response(
            200,
            content=json_com_decimais(
                {
                    "id": "pay_demo0001",
                    "status": "PENDING",
                    "billingType": "PIX",
                    "value": Decimal("19.99"),
                    "netValue": Decimal("18.89"),
                    "dueDate": "2026-12-31",
                    "customer": "cus_demo0001",
                    "invoiceUrl": "https://sandbox.asaas.com/i/pay_demo0001",
                    "externalReference": "12345678901",
                }
            ),
            headers=CABECALHO_JSON,
        )
    )
    http_falso.get(f"{BASE_ASAAS}/payments/pay_demo0001/pixQrCode").mock(
        return_value=httpx.Response(
            200,
            json={
                "payload": payload,
                "encodedImage": "",
                "expirationDate": "2026-12-31 23:59:59",
            },
        )
    )
    return rota_cliente, rota_pagamento


def test_post_charges_cria_pix_com_respx(client, http_falso, db_session) -> None:
    """Happy path de `POST /charges`: BR Code valido do manual; txid `***` vira None."""
    rota_cliente, rota_pagamento = _mock_asaas_pix(http_falso, BRCODE_DINAMICO_MANUAL)

    resposta = client.post("/charges", content=_corpo_carga("1999"), headers=CABECALHO_JSON)

    assert resposta.status_code == 201
    dados = resposta.json()
    assert dados["asaas_payment_id"] == "pay_demo0001"
    assert dados["amount_cents"] == 1999
    assert dados["status"] == "PENDING"
    assert dados["pix_qr_code"]["payload"] == BRCODE_DINAMICO_MANUAL
    assert dados["pix_qr_code"]["txid"] is None
    assert dados["pix_qr_code"]["expiration_date"] == "2026-12-31 23:59:59"
    assert contar(db_session, "charges") == 1

    requisicao = rota_pagamento.calls[0].request
    assert requisicao.headers["access_token"] == settings.ASAAS_API_KEY
    assert not requisicao.headers["access_token"].startswith("Bearer ")
    assert requisicao.headers["user-agent"] == "asaas-payment-ledger-v1"
    assert b'"value": 19.99' in requisicao.content
    assert rota_cliente.calls[0].request.headers["access_token"] == settings.ASAAS_API_KEY


def test_post_charges_devolve_txid_do_brcode_valido(
    client, http_falso, db_session
) -> None:
    """BR Code valido com txid em 62-05: o txid extraido aparece em `pix_qr_code.txid`."""
    payload = montar_brcode(txid="PEDIDO20261220001")
    _mock_asaas_pix(http_falso, payload)

    resposta = client.post("/charges", content=_corpo_carga("1999"), headers=CABECALHO_JSON)

    assert resposta.status_code == 201
    assert resposta.json()["pix_qr_code"]["txid"] == "PEDIDO20261220001"
    assert contar(db_session, "charges") == 1


def test_post_charges_tolera_brcode_invalido(client, http_falso, db_session) -> None:
    """BR Code invalido nao derruba a cobranca: 201, payload repassado e txid None."""
    _mock_asaas_pix(http_falso, "00020126demo")

    resposta = client.post("/charges", content=_corpo_carga("1999"), headers=CABECALHO_JSON)

    assert resposta.status_code == 201
    qr = resposta.json()["pix_qr_code"]
    assert qr["payload"] == "00020126demo"
    assert qr["txid"] is None
    assert contar(db_session, "charges") == 1


def test_pix_qr_code_normaliza_expiracao_e_aceita_txid() -> None:
    """Schema: expiracao fora de `YYYY-MM-DD HH:MM:SS` vira None; `txid` e repassado."""
    valido = PixQrCodeResponse(
        payload="x", expiration_date="2026-12-31 23:59:59", txid="PEDIDO20261220001"
    )
    assert valido.expiration_date == "2026-12-31 23:59:59"
    assert valido.txid == "PEDIDO20261220001"
    invalido = PixQrCodeResponse(payload="x", expiration_date="31/12/2026 23:59")
    assert invalido.expiration_date is None
    assert PixQrCodeResponse().txid is None
