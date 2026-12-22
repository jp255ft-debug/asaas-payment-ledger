"""Fase 8 — BR Code (Pix Copia e Cola): TLV, CRC16, GUI, URL e txid."""

import pytest

from app.services.pix_brcode import crc16_ccitt, interpretar_brcode
from factories import BRCODE_DINAMICO_MANUAL, BRCODE_ESTATICO_MANUAL, montar_brcode


def test_crc16_confere_com_os_exemplos_do_manual() -> None:
    """Vetores oficiais do Manual de Padroes para Iniciacao do Pix v2.11.0 (p. 14 e 29)."""
    assert crc16_ccitt(BRCODE_ESTATICO_MANUAL[:-4]) == "1D3D"
    assert crc16_ccitt(BRCODE_DINAMICO_MANUAL[:-4]) == "64E4"


def test_brcode_estatico_do_manual_e_valido() -> None:
    """QR estatico (p. 14): chave em 26-01, valor `0000`, txid `***` vira None."""
    info = interpretar_brcode(BRCODE_ESTATICO_MANUAL)
    assert info.valido is True
    assert info.erros == ()
    assert info.chave == "123e4567-e12b-12d1-a456-426655440000"
    assert info.url is None
    assert info.txid is None
    assert info.valor is None  # o exemplo do manual tem 52-04 (`0000`, MCC), nao 54


def test_brcode_dinamico_do_manual_e_valido() -> None:
    """QR dinamico (p. 29): URL em 26-25, sem protocolo e com ate 77 caracteres."""
    info = interpretar_brcode(BRCODE_DINAMICO_MANUAL)
    assert info.valido is True
    assert info.url == "pix.example.com/8b3da2f39a4140d1a91abd93113bd441"
    assert info.chave is None
    assert info.txid is None


def test_txid_alfanumerico_e_extraido_como_texto() -> None:
    """`62-05` alfanumerico (ex.: idempotencia do pedido) e devolvido como texto."""
    info = interpretar_brcode(montar_brcode(txid="PEDIDO20261220001"))
    assert info.valido is True
    assert info.txid == "PEDIDO20261220001"


def test_txid_de_cobranca_aceita_ate_35_caracteres_no_qr_dinamico() -> None:
    """QR dinamico (API Pix): txid de 26 a 35 caracteres alfanumericos (secao 5.3.1)."""
    info = interpretar_brcode(montar_brcode(url="pix.example.com/abc", txid="A" * 35))
    assert info.valido is True
    assert info.txid == "A" * 35


@pytest.mark.parametrize(
    ("txid", "trecho"),
    [
        ("PEDIDO-1", "alfanumerico"),
        ("PEDIDO 1", "alfanumerico"),
        ("P" * 26, "limite de 25"),
        ("P" * 36, "limite de 25"),
    ],
)
def test_txid_invalido_e_reportado(txid: str, trecho: str) -> None:
    """Charset `[A-Za-z0-9]` e limite de 25 caracteres no QR estatico."""
    info = interpretar_brcode(montar_brcode(txid=txid))
    assert info.valido is False
    assert any(trecho in erro for erro in info.erros)
    assert info.txid is None


def test_crc16_invalido_derruba_o_payload_inteiro() -> None:
    """Um digito trocado no CRC (1D3D -> 1D3E) invalida e zera os campos extraidos."""
    info = interpretar_brcode(BRCODE_ESTATICO_MANUAL[:-1] + "E")
    assert info.valido is False
    assert any("CRC16 invalido" in erro for erro in info.erros)
    assert info.chave is None and info.url is None and info.txid is None


@pytest.mark.parametrize(
    ("campo", "valor", "trecho"),
    [
        ("moeda", "840", "moeda"),
        ("pais", "US", "pais"),
        ("gui", "br.gov.bcb.outro", "GUI"),
        ("valor", "19,99", "valor"),
    ],
)
def test_campos_obrigatorios_invalidos_sao_reportados(
    campo: str, valor: str, trecho: str
) -> None:
    """Moeda 986, pais BR, GUI `br.gov.bcb.pix` e valor decimal sao conferidos."""
    info = interpretar_brcode(montar_brcode(**{campo: valor}))
    assert info.valido is False
    assert any(trecho in erro for erro in info.erros)


@pytest.mark.parametrize(
    ("url", "trecho"),
    [
        ("https://pix.example.com/abc", "protocolo"),
        ("HTTP://pix.example.com/abc", "protocolo"),
    ],
)
def test_url_de_qr_dinamico_com_protocolo_e_reportada(url: str, trecho: str) -> None:
    """URL do QR dinamico vai sem protocolo (secao 2.5.2)."""
    info = interpretar_brcode(montar_brcode(url=url))
    assert info.valido is False
    assert any(trecho in erro for erro in info.erros)


def test_url_de_77_caracteres_e_aceita_no_limite_do_template() -> None:
    """URL de 77 caracteres = template 26 com 99 (limite do TLV de 2 digitos)."""
    url = "pix.example.com/" + "a" * 61
    assert len(url) == 77
    info = interpretar_brcode(montar_brcode(url=url))
    assert info.valido is True
    assert info.url == url


@pytest.mark.parametrize(
    "payload",
    [None, "", "00020126demo", BRCODE_ESTATICO_MANUAL[:-1], "00020163041234"],
)
def test_payload_ausente_ou_malformado_e_invalido(payload: str | None) -> None:
    """Ausente, vazio, lixo ou truncado: `valido=False` com erro, nunca excecao."""
    info = interpretar_brcode(payload)
    assert info.valido is False
    assert info.erros
    assert info.txid is None
