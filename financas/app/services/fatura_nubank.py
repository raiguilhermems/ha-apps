"""Leitura do OFX da fatura do Nubank (cartão de crédito).

O arquivo é OFX 1.02 (SGML): as tags não são fechadas, e cada lançamento fica entre <STMTTRN> e </STMTTRN>.
O conteúdo vem em UTF-8, mesmo que o cabeçalho diga CHARSET:1252; por isso tentamos UTF-8 antes de cp1252.

Como o arquivo é classificado:
- compra (à vista ou parcelada): TRNAMT negativo; o valor da compra é o módulo.
- "Desconto Antecipação <loja>": crédito que reduz a fatura; liga-se à compra pelo FITID.
- 'Estorno de "<loja>" (<nome>)': crédito que devolve valor; diminui o total.
- "Pagamento recebido": pagamento da fatura; é ignorado.
- FITID identifica o plano da compra: todas as parcelas de uma compra parcelada têm o mesmo FITID.
- BALAMT (em LEDGERBAL) é o total da fatura, com sinal negativo no arquivo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

PARCELA_RE = re.compile(r"Parcela\s+(\d+)\s*/\s*(\d+)", re.IGNORECASE)
LIMPA_RE = re.compile(r"\s*-?\s*Parcela\s+\d+\s*/\s*\d+", re.IGNORECASE)
IGNORAR_RE = re.compile(r"^\s*pagamento\s+recebido", re.IGNORECASE)
DESCONTO_RE = re.compile(r"^desconto\s+antecipa[cç][aã]o\s+", re.IGNORECASE)
ESTORNO_RE = re.compile(r"^estorno\b", re.IGNORECASE)
ESTORNO_DE_RE = re.compile(r"^estorno\s+de\s+[\"“]?(.+?)[\"”]?\s*(\(.*\))?\s*$", re.IGNORECASE)

_LANCAMENTO_RE = re.compile(r"<STMTTRN>(.*?)</STMTTRN>", re.S)
_TAG_RE = re.compile(r"<(\w+)>([^<\r\n]*)")
_BALAMT_RE = re.compile(r"<BALAMT>([^<\s]+)")


@dataclass
class LinhaFatura:
    data: date  # data da compra
    nome_original: str  # título como vem no arquivo (usado para reconhecer duplicidades)
    nome: str  # título limpo, sem "Parcela x/y"
    parcela: int  # parcela atual, como aparece na fatura
    total: int  # total de parcelas
    valor_cents: int  # valor de cada parcela (ou da compra à vista)
    parcelado: bool = True  # False: compra à vista (vencimento), só para registro
    fitid: str = ""  # identificador do plano da compra no banco (igual em todas as parcelas)


@dataclass
class DescontoLinha:
    data: date
    nome_original: str  # memo como vem no arquivo
    nome: str  # estabelecimento, sem o prefixo "Desconto Antecipação"
    valor_cents: int  # quanto foi descontado (sempre positivo)
    fitid: str = ""  # liga o desconto à compra (mesmo FITID das parcelas)


@dataclass
class EstornoLinha:
    data: date
    nome_original: str
    nome: str  # estabelecimento da compra estornada
    valor_cents: int  # valor devolvido, em positivo
    fitid: str = ""


@dataclass
class _Lancamento:
    fitid: str
    data: date
    memo: str
    valor_cents: int  # com sinal, como no arquivo: compra negativa, crédito positivo


def decodifica(conteudo: bytes) -> str:
    try:
        return conteudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        return conteudo.decode("cp1252")


def valor_para_centavos(texto: str) -> int:
    """Aceita "1.234,56" (brasileiro) e "-1234.56" (OFX)."""
    t = texto.strip().replace("R$", "").replace(" ", "").replace(" ", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        valor = Decimal(t)
    except InvalidOperation:
        raise ValueError(f"Valor inválido: {texto!r}")
    return int((valor * 100).to_integral_value())


def limpa_nome(titulo: str) -> str:
    return " ".join(LIMPA_RE.sub("", titulo).split())


def chave_nome(nome: str) -> str:
    return " ".join(nome.lower().split())


def _data_ofx(texto: str) -> date:
    t = texto.strip()[:8]  # AAAAMMDD, antes do horário e do fuso
    return date(int(t[:4]), int(t[4:6]), int(t[6:8]))


def _tags(bloco: str) -> dict[str, str]:
    return {k: v.strip() for k, v in _TAG_RE.findall(bloco)}


def _lancamentos(conteudo: bytes) -> list[_Lancamento]:
    texto = decodifica(conteudo)
    if "<OFX>" not in texto.upper():
        raise ValueError("Arquivo sem os dados da fatura. Confira se é o OFX da fatura do Nubank.")
    saida = []
    for bloco in _LANCAMENTO_RE.findall(texto):
        t = _tags(bloco)
        try:
            saida.append(
                _Lancamento(
                    fitid=t.get("FITID", ""),
                    data=_data_ofx(t["DTPOSTED"]),
                    memo=t.get("MEMO", "").strip(),
                    valor_cents=valor_para_centavos(t["TRNAMT"]),
                )
            )
        except (KeyError, ValueError):
            raise ValueError("Lançamento sem data ou valor no OFX. Confira o arquivo.")
    return saida


def _compras(conteudo: bytes, so_parcelados: bool) -> list[LinhaFatura]:
    linhas: list[LinhaFatura] = []
    for l in _lancamentos(conteudo):
        memo = l.memo
        if l.valor_cents >= 0 or IGNORAR_RE.search(memo) or ESTORNO_RE.match(memo) or DESCONTO_RE.match(memo):
            continue  # crédito não é compra: pagamento, estorno e desconto têm leitores próprios
        valor = -l.valor_cents
        m = PARCELA_RE.search(memo)
        if m:
            parcela, total = int(m.group(1)), int(m.group(2))
            if not 1 <= parcela <= total:
                continue
            parcelado = True
        else:
            if so_parcelados:
                continue
            parcela, total, parcelado = 0, 0, False
        linhas.append(
            LinhaFatura(
                data=l.data,
                nome_original=memo,
                nome=limpa_nome(memo),
                parcela=parcela,
                total=total,
                valor_cents=valor,
                parcelado=parcelado,
                fitid=l.fitid,
            )
        )
    return linhas


def ler_fatura(conteudo: bytes) -> list[LinhaFatura]:
    """Só as compras parceladas (usado pelo cadastro de parcelados)."""
    return _compras(conteudo, so_parcelados=True)


def ler_fatura_completa(conteudo: bytes) -> list[LinhaFatura]:
    """Todas as compras da fatura, parceladas e à vista. Pagamentos, estornos e descontos saem."""
    return _compras(conteudo, so_parcelados=False)


def ler_descontos(conteudo: bytes) -> list[DescontoLinha]:
    """Descontos por antecipação. Uma linha por desconto, com o FITID da compra a que se refere."""
    saida = []
    for l in _lancamentos(conteudo):
        m = DESCONTO_RE.match(l.memo)
        if not m or l.valor_cents <= 0:
            continue
        saida.append(
            DescontoLinha(
                data=l.data,
                nome_original=l.memo,
                nome=limpa_nome(l.memo[m.end():]),
                valor_cents=l.valor_cents,
                fitid=l.fitid,
            )
        )
    return saida


def ler_estornos(conteudo: bytes) -> list[EstornoLinha]:
    """Estornos. Diminuem o total da fatura, mas não viram compra."""
    saida = []
    for l in _lancamentos(conteudo):
        if not ESTORNO_RE.match(l.memo) or l.valor_cents <= 0:
            continue
        m = ESTORNO_DE_RE.match(l.memo)
        nome = limpa_nome(m.group(1)) if m else limpa_nome(l.memo)
        saida.append(
            EstornoLinha(
                data=l.data,
                nome_original=l.memo,
                nome=nome,
                valor_cents=l.valor_cents,
                fitid=l.fitid,
            )
        )
    return saida


def ler_saldo(conteudo: bytes) -> int | None:
    """Total da fatura pelo BALAMT, em centavos e positivo. None se o arquivo não traz o saldo."""
    m = _BALAMT_RE.search(decodifica(conteudo))
    if not m:
        return None
    return -valor_para_centavos(m.group(1))
