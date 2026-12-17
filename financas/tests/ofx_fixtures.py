"""Fixtures de fatura para os testes.

As fixtures são escritas como linhas (data, título, valor). Este módulo gera, a partir delas, um OFX
no formato do Nubank e chama os leitores de verdade (app.services.fatura_nubank). Assim o leitor de OFX
é o que os testes exercitam, mesmo quando a fixture é escrita como tabela.

Regras da conversão:
- valor positivo = compra (TRNAMT negativo); "Pagamento", "Estorno" e "Desconto" são créditos;
- parcelas da mesma compra recebem o mesmo FITID; compras diferentes, FITIDs diferentes;
- descontos e estornos saem sem FITID, então são ligados à compra pelo nome (como em um arquivo sem FITID).
"""

import csv
import hashlib
import io
import re
from datetime import date

from app.services import fatura_nubank as _f
from app.services.fatura_nubank import (
    DESCONTO_RE,
    ESTORNO_RE,
    IGNORAR_RE,
    PARCELA_RE,
    limpa_nome,
    valor_para_centavos,
)

__all__ = ["csv_para_ofx", "ler_fatura", "ler_fatura_completa", "ler_descontos", "ler_estornos", "ler_saldo"]


def _md5(texto: str) -> str:
    return hashlib.md5(texto.encode("utf-8")).hexdigest()


def _ofx_data(iso: str) -> str:
    return iso.replace("-", "") + "120000[0:GMT]"


def csv_para_ofx(conteudo) -> bytes:
    """Converte a fixture em linhas para OFX (bytes). Se já for OFX, devolve como está."""
    texto = conteudo.decode("utf-8") if isinstance(conteudo, bytes) else conteudo
    if "<OFX>" in texto.upper():
        return texto.encode("utf-8")

    linhas = []
    for row in csv.DictReader(io.StringIO(texto)):
        titulo = row["title"].strip()
        data = row["date"].strip()
        valor = valor_para_centavos(row["amount"])
        linhas.append((data, titulo, valor))

    # Compras parceladas: um FITID por compra (nome, total, valor), com parcelas distintas por compra
    compras: dict[tuple, list[set]] = {}
    fitids: list[str] = []
    credito = []
    for data, titulo, valor in linhas:
        ehcredito = bool(DESCONTO_RE.match(titulo) or ESTORNO_RE.match(titulo) or IGNORAR_RE.search(titulo))
        credito.append(ehcredito or valor < 0)
        m = PARCELA_RE.search(titulo)
        if ehcredito or valor < 0:
            fitids.append("")
            continue
        if not m:
            fitids.append(_md5(f"avista|{titulo}|{data}|{valor}"))
            continue
        parcela, total = int(m.group(1)), int(m.group(2))
        chave = (limpa_nome(titulo), total, abs(valor))
        grupos = compras.setdefault(chave, [])
        for n, usadas in enumerate(grupos):
            if parcela not in usadas:
                usadas.add(parcela)
                fitids.append(_md5(f"{chave}|{n}"))
                break
        else:
            grupos.append({parcela})
            fitids.append(_md5(f"{chave}|{len(grupos) - 1}"))

    # Descontos e estornos sem FITID: ligação pelo nome, como num arquivo sem FITID
    trans = []
    total_compras = 0
    total_creditos_fatura = 0
    for (data, titulo, valor), fitid, ehcredito_valor in zip(linhas, fitids, credito):
        if ehcredito_valor and (DESCONTO_RE.match(titulo) or ESTORNO_RE.match(titulo)):
            trans.append(("CREDIT", data, titulo, abs(valor), ""))
            total_creditos_fatura += abs(valor)
        elif IGNORAR_RE.search(titulo):
            trans.append(("CREDIT", data, titulo, abs(valor), ""))
        elif valor < 0:
            trans.append(("CREDIT", data, titulo, abs(valor), ""))
        else:
            trans.append(("DEBIT", data, titulo, -abs(valor), fitid))
            total_compras += abs(valor)

    saldo = total_compras - total_creditos_fatura
    datas = [d for d, *_ in linhas] or [date.today().isoformat()]
    corpo = []
    for tipo, data, titulo, valor, fitid in trans:
        corpo.append(
            "<STMTTRN>\n"
            f"<TRNTYPE>{tipo}\n"
            f"<DTPOSTED>{_ofx_data(data)}\n"
            f"<TRNAMT>{valor / 100:.2f}\n"
            f"<FITID>{fitid or _md5(titulo + data + str(valor))}\n"
            f"<MEMO>{titulo}\n"
            "</STMTTRN>"
        )
    cabecalho = (
        "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nSECURITY:NONE\nENCODING:USASCII\n"
        "CHARSET:1252\nCOMPRESSION:NONE\nOLDFILEUID:NONE\nNEWFILEUID:NONE\n\n"
    )
    documento = (
        cabecalho + "<OFX>\n<CREDITCARDMSGSRSV1>\n<CCSTMTTRNRS>\n<CCSTMTRS>\n<CURDEF>BRL\n"
        "<BANKTRANLIST>\n"
        f"<DTSTART>{min(datas).replace('-', '')}\n<DTEND>{max(datas).replace('-', '')}\n"
        + "\n".join(corpo)
        + "\n</BANKTRANLIST>\n<LEDGERBAL>\n"
        f"<BALAMT>{-saldo / 100:.2f}\n<DTASOF>{max(datas).replace('-', '')}120000[0:GMT]\n"
        "</LEDGERBAL>\n</CCSTMTRS>\n</CCSTMTTRNRS>\n</CREDITCARDMSGSRSV1>\n</OFX>\n"
    )
    return documento.encode("utf-8")


def ler_fatura(conteudo):
    return _f.ler_fatura(csv_para_ofx(conteudo))


def ler_fatura_completa(conteudo):
    return _f.ler_fatura_completa(csv_para_ofx(conteudo))


def ler_descontos(conteudo):
    return _f.ler_descontos(csv_para_ofx(conteudo))


def ler_estornos(conteudo):
    return _f.ler_estornos(csv_para_ofx(conteudo))


def ler_saldo(conteudo):
    return _f.ler_saldo(csv_para_ofx(conteudo))
