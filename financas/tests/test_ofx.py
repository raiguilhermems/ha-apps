"""Leitura do OFX da fatura do Nubank: classificação, FITID, desconto e saldo (BALAMT)."""

from datetime import date

from sqlmodel import select

from app.models import InstallmentPlan
from app.services.fatura_nubank import (
    ler_descontos,
    ler_estornos,
    ler_fatura_completa,
    ler_saldo,
)
from app.services.importacao import diferenca_total, gravar, montar_previa, total_do_arquivo

VENC = date(2026, 12, 10)


def lanc(tipo: str, data: str, valor: str, fitid: str, memo: str) -> str:
    return (
        "<STMTTRN>\n"
        f"<TRNTYPE>{tipo}\n<DTPOSTED>{data}120000[0:GMT]\n<TRNAMT>{valor}\n"
        f"<FITID>{fitid}\n<MEMO>{memo}\n</STMTTRN>\n"
    )


def ofx(saldo: str, *lancamentos: str) -> bytes:
    corpo = "".join(lancamentos)
    texto = (
        "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nSECURITY:NONE\nENCODING:USASCII\n"
        "CHARSET:1252\nCOMPRESSION:NONE\nOLDFILEUID:NONE\nNEWFILEUID:NONE\n\n"
        "<OFX>\n<CREDITCARDMSGSRSV1>\n<CCSTMTTRNRS>\n<CCSTMTRS>\n<CURDEF>BRL\n<BANKTRANLIST>\n"
        + corpo
        + "</BANKTRANLIST>\n<LEDGERBAL>\n"
        f"<BALAMT>{saldo}\n<DTASOF>20261201120000[0:GMT]\n</LEDGERBAL>\n"
        "</CCSTMTRS>\n</CCSTMTTRNRS>\n</CREDITCARDMSGSRSV1>\n</OFX>\n"
    )
    return texto.encode("utf-8")


FIT_A = "6aa00000-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
FIT_B = "6bb00000-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def fatura_amazon() -> bytes:
    return ofx(
        "-600.00",
        lanc("DEBIT", "20261101", "-100.00", FIT_A, "Amazon - Parcela 1/2"),
        lanc("DEBIT", "20261101", "-100.00", FIT_A, "Amazon - Parcela 2/2"),
        lanc("DEBIT", "20261102", "-250.00", FIT_B, "Amazon - Parcela 1/3"),
        lanc("DEBIT", "20261102", "-250.00", FIT_B, "Amazon - Parcela 2/3"),
        lanc("CREDIT", "20261103", "0.31", FIT_B, "Desconto Antecipação Amazon"),
        lanc("CREDIT", "20261104", "10.00", "6cc", "Pagamento recebido"),
    )


def test_classifica_compra_desconto_pagamento_e_saldo():
    dados = fatura_amazon()
    assert len(ler_fatura_completa(dados)) == 4
    assert [d.valor_cents for d in ler_descontos(dados)] == [31]
    assert ler_estornos(dados) == []
    assert ler_saldo(dados) == 60000


def test_fitid_identifica_o_plano_da_compra():
    linhas = ler_fatura_completa(fatura_amazon())
    assert {l.fitid for l in linhas if l.total == 2} == {FIT_A}
    assert {l.fitid for l in linhas if l.total == 3} == {FIT_B}


def test_desconto_liga_pelo_fitid_mesmo_com_duas_compras_do_mesmo_nome(session):
    dados = fatura_amazon()
    previa = montar_previa(session, ler_fatura_completa(dados), "Nubank", VENC, ler_descontos(dados))
    desconto_por_fitid = {p["linha"].fitid: p["desconto_cents"] for p in previa}
    assert desconto_por_fitid == {FIT_A: 0, FIT_B: 31}


def test_compras_iguais_com_fitids_diferentes_viram_planos_diferentes(session):
    dados = ofx(
        "-220.00",
        lanc("DEBIT", "20261101", "-110.00", FIT_A, "Mercado*Mercadolivre - Parcela 1/2"),
        lanc("DEBIT", "20261102", "-110.00", FIT_B, "Mercado*Mercadolivre - Parcela 1/2"),
    )
    linhas = ler_fatura_completa(dados)
    previa = montar_previa(session, linhas, "Nubank", VENC)
    gravar(session, "Nubank", VENC, [
        {"linha": p["linha"], "status": p["status"], "incluir": True, "atualizar": False,
         "nome": p["linha"].nome, "categorias": "", "plano_id": None, "grupo": p["grupo"],
         "desconto_cents": 0, "terceiro": False, "pessoa": "", "dividido_cents": 0}
        for p in previa
    ])
    planos = session.exec(select(InstallmentPlan)).all()
    assert len(planos) == 2
    assert {p.origem_fitid for p in planos} == {FIT_A, FIT_B}


def test_um_centavo_de_diferenca_no_saldo_nao_gera_aviso():
    # O saldo do banco pode ficar 1 centavo abaixo da soma das compras (arredondamento)
    dados = ofx("-100.01", lanc("DEBIT", "20261101", "-100.00", FIT_A, "Loja - Parcela 1/2"))
    linhas = ler_fatura_completa(dados)
    assert total_do_arquivo(linhas) == 10000
    assert diferenca_total(linhas, ler_saldo(dados)) == 0


def test_diferenca_maior_que_um_centavo_gera_aviso():
    dados = ofx("-100.00", lanc("DEBIT", "20261101", "-100.00", FIT_A, "Loja - Parcela 1/2"))
    linhas = ler_fatura_completa(dados)
    assert diferenca_total(linhas, 16000) == 6000


def test_estorno_diminui_o_total():
    dados = ofx(
        "-80.00",
        lanc("DEBIT", "20261101", "-100.00", FIT_A, "Loja - Parcela 1/2"),
        lanc("CREDIT", "20261102", "20.00", "6dd", 'Estorno de "Loja" (Loja Ltda)'),
    )
    estornos = ler_estornos(dados)
    assert [e.nome for e in estornos] == ["Loja"]
    assert total_do_arquivo(ler_fatura_completa(dados), estornos=estornos) == 8000
