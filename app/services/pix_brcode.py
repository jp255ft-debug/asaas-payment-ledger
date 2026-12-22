"""Parser do BR Code (Pix Copia e Cola) devolvido pelo Asaas (Fase 8).

Modulo puro (sem `Session`, sem HTTP): le a string EMV-QRCPS MPM do QR Code Pix,
confere o CRC16 (polinomio 0x1021, inicial 0xFFFF) e extrai `txid`, chave e URL.
Referencia: Manual de Padroes para Iniciacao do Pix v2.11.0 (BCB), secoes 2.5 a
2.7 e 3.1 (ver `docs/asaas-spec.md`, secao 2.5).

O `payload` e dado de terceiro e o QR e auxiliar: este modulo NUNCA levanta
excecao e so devolve os campos quando TODAS as validacoes passam (`valido=True`).
Quem decide o que fazer com um payload invalido e o `charge_service` (loga aviso
e segue com a cobranca).
"""

import re
from dataclasses import dataclass

GUI_PIX = "br.gov.bcb.pix"
MOEDA_BRL = "986"
PAIS_BR = "BR"
TAMANHO_MAX_URL = 77

_TXID_MAX_ESTATICO = 25
_TXID_MAX_COBRANCA = 35
_TXID_AUSENTE = "***"
_CABECALHO_TLV_RE = re.compile(r"^[0-9]{4}$")
_ALFANUMERICO_RE = re.compile(r"^[A-Za-z0-9]+$")
_VALOR_RE = re.compile(r"^[0-9]{1,10}(?:\.[0-9]{1,2})?$")
_CRC_RE = re.compile(r"^[0-9A-Fa-f]{4}$")


@dataclass(frozen=True)
class BrCodeInfo:
    """Campos extraidos do BR Code; so vem preenchidos quando `valido` e True."""

    valido: bool
    txid: str | None = None
    url: str | None = None
    chave: str | None = None
    valor: str | None = None
    erros: tuple[str, ...] = ()


def crc16_ccitt(texto: str) -> str:
    """CRC16-CCITT (polinomio 0x1021, inicial 0xFFFF) em 4 digitos hexadecimais."""
    crc = 0xFFFF
    for byte in texto.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def _ler_tlv(texto: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Quebra o texto em campos TLV: id (2 digitos), tamanho (2 digitos), valor."""
    campos: list[tuple[str, str]] = []
    erros: list[str] = []
    posicao = 0
    while posicao < len(texto):
        cabecalho = texto[posicao : posicao + 4]
        if not _CABECALHO_TLV_RE.fullmatch(cabecalho):
            erros.append(f"TLV invalido na posicao {posicao}")
            break
        identificador, tamanho = cabecalho[:2], int(cabecalho[2:])
        valor = texto[posicao + 4 : posicao + 4 + tamanho]
        if len(valor) != tamanho:
            erros.append(
                f"campo {identificador} declara {tamanho} caracteres mas ha {len(valor)}"
            )
            break
        campos.append((identificador, valor))
        posicao += 4 + tamanho
    return campos, erros


def _template_pix(campos: list[tuple[str, str]], erros: list[str]) -> str | None:
    """Acha o template Merchant Account Information (26 a 51) com a GUI do Pix."""
    for identificador, valor in campos:
        if identificador.isdigit() and 26 <= int(identificador) <= 51:
            subcampos, _ = _ler_tlv(valor)
            if dict(subcampos).get("00", "").lower() == GUI_PIX.lower():
                return valor
    erros.append(f"GUI {GUI_PIX} ausente no BR Code")
    return None


def _validar_url(url: str, erros: list[str]) -> None:
    """URL do QR dinamico: sem protocolo e com ate 77 caracteres (secao 2.5.2).

    O limite de 77 tambem decorre do TLV: o template 26 comporta ate 99
    caracteres (`18` da GUI + `4` do subcampo 25 + `77` da URL).
    """
    if "://" in url:
        erros.append("URL do QR dinamico nao pode conter protocolo (http:// ou https://)")
    if len(url) > TAMANHO_MAX_URL:
        erros.append(
            f"URL do QR dinamico excede {TAMANHO_MAX_URL} caracteres (tem {len(url)})"
        )


def _validar_txid(txid: str, *, dinamico: bool, erros: list[str]) -> str | None:
    """Valida o campo 62-05: `***` = ausente; estatico ate 25, cobranca ate 35."""
    if txid == _TXID_AUSENTE:
        return None
    if not _ALFANUMERICO_RE.fullmatch(txid):
        erros.append("txid (62-05) deve ser alfanumerico (A-Z, a-z, 0-9)")
        return None
    limite = _TXID_MAX_COBRANCA if dinamico else _TXID_MAX_ESTATICO
    if len(txid) > limite:
        erros.append(
            f"txid (62-05) com {len(txid)} caracteres excede o limite de {limite}"
        )
        return None
    return txid


def _validar_crc(payload: str, erros: list[str]) -> None:
    """Confere o campo 63 (CRC16) no fim do payload; anota erro se divergir."""
    if len(payload) < 8 or payload[-8:-4] != "6304":
        erros.append("campo 63 (CRC16) ausente ou fora do fim do payload")
        return
    informado = payload[-4:]
    if not _CRC_RE.fullmatch(informado):
        erros.append("CRC16 informado nao e hexadecimal")
        return
    calculado = crc16_ccitt(payload[:-4])
    if informado.upper() != calculado:
        erros.append(
            f"CRC16 invalido: informado {informado.upper()}, calculado {calculado}"
        )


def interpretar_brcode(payload: str | None) -> BrCodeInfo:
    """Interpreta o BR Code: TLV, GUI Pix, moeda, pais, valor, txid e CRC16."""
    if not isinstance(payload, str) or not payload:
        return BrCodeInfo(valido=False, erros=("payload do QR Code ausente ou vazio",))

    erros: list[str] = []
    if not payload.isascii():
        erros.append("payload contem caracteres fora do ASCII")

    campos, erros_tlv = _ler_tlv(payload)
    erros.extend(erros_tlv)

    mapa: dict[str, str] = {}
    for identificador, valor in campos:
        if identificador in mapa:
            erros.append(f"campo {identificador} duplicado no BR Code")
        mapa[identificador] = valor

    if mapa.get("00") != "01":
        erros.append("campo 00 (Payload Format Indicator) diferente de 01")
    if mapa.get("53") != MOEDA_BRL:
        erros.append(f"campo 53 (moeda) diferente de {MOEDA_BRL}")
    if mapa.get("58") != PAIS_BR:
        erros.append(f"campo 58 (pais) diferente de {PAIS_BR}")

    campo_valor = mapa.get("54")
    if campo_valor is not None and not _VALOR_RE.fullmatch(campo_valor):
        erros.append("campo 54 (valor) fora do formato decimal (ex.: 19.99)")

    chave: str | None = None
    url: str | None = None
    txid: str | None = None
    template = _template_pix(campos, erros)
    if template is not None:
        subcampos, erros_sub = _ler_tlv(template)
        erros.extend(erros_sub)
        submapa = dict(subcampos)
        chave = submapa.get("01") or None
        url = submapa.get("25") or None
        if chave is None and url is None:
            erros.append("template Pix sem chave (01) nem URL (25)")
        if url is not None:
            _validar_url(url, erros)

    additional = mapa.get("62")
    if additional is not None:
        subcampos, erros_sub = _ler_tlv(additional)
        erros.extend(erros_sub)
        txid_bruto = dict(subcampos).get("05")
        if txid_bruto is not None:
            txid = _validar_txid(txid_bruto, dinamico=url is not None, erros=erros)

    _validar_crc(payload, erros)

    if erros:
        return BrCodeInfo(valido=False, erros=tuple(erros))
    return BrCodeInfo(
        valido=True,
        txid=txid,
        url=url,
        chave=chave,
        valor=campo_valor,
    )
