"""Estornos do CSV: lidos só para conhecimento, sem entrar na importação."""

from datetime import date

from app.services.fatura_nubank import LinhaFatura
from ofx_fixtures import ler_estornos, ler_fatura_completa
from app.services.importacao import diferenca_total, estornos_previa, marcar_possiveis_estornos


CSV = (
    "date,title,amount\n"
    '2026-10-06,"Shopee *Toysstation - Parcela 1/2","123,99"\n'
    '2026-10-24,"Estorno de ""Shopee *Toysstation"" (Shopee)","-123,99"\n'
    '2026-10-10,"Mercado - Parcela 2/3","50,00"\n'
).encode()


def test_ler_estornos_pega_so_os_estornos():
    estornos = ler_estornos(CSV)
    assert len(estornos) == 1
    e = estornos[0]
    assert e.data == date(2026, 10, 24)
    assert e.nome == "Shopee *Toysstation"
    assert e.valor_cents == 12399


def test_estorno_nao_vira_compra_na_importacao():
    nomes = [l.nome for l in ler_fatura_completa(CSV)]
    assert nomes == ["Shopee *Toysstation", "Mercado"]


def _linha(nome, valor, parcelado=True):
    return LinhaFatura(data=date(2026, 10, 1), nome_original=nome, nome=nome,
                       parcela=1, total=2, valor_cents=valor, parcelado=parcelado)


def test_estorno_mostra_se_a_compra_esta_na_previa():
    estornos = ler_estornos(CSV)
    previa = [{"nome": "Shopee *Toysstation", "linha": _linha("Shopee *Toysstation", 12399)},
              {"nome": "Mercado", "linha": _linha("Mercado", 5000)}]
    achados = estornos_previa(previa, estornos)
    assert achados[0]["compra_na_previa"] is True

    achados = estornos_previa([{"nome": "Mercado", "linha": _linha("Mercado", 5000)}], estornos)
    assert achados[0]["compra_na_previa"] is False


def test_a_vista_so_casa_com_o_mesmo_valor():
    estornos = ler_estornos(CSV)  # estorno de 123,99
    avista_outro_valor = [{"nome": "Shopee *Toysstation",
                           "linha": _linha("Shopee *Toysstation", 9900, parcelado=False)}]
    assert estornos_previa(avista_outro_valor, estornos)[0]["compra_na_previa"] is False

    avista_mesmo_valor = [{"nome": "Shopee *Toysstation",
                           "linha": _linha("Shopee *Toysstation", 12399, parcelado=False)}]
    assert estornos_previa(avista_mesmo_valor, estornos)[0]["compra_na_previa"] is True


def test_marca_possivel_estorno_na_previa():
    estornos = ler_estornos(CSV)
    previa = [{"nome": "Shopee *Toysstation", "linha": _linha("Shopee *Toysstation", 12399)},
              {"nome": "Mercado", "linha": _linha("Mercado", 5000)}]
    marcar_possiveis_estornos(previa, estornos)
    assert [r["possivel_estorno"] for r in previa] == [True, False]


def test_diferenca_desconta_estornos():
    # Fatura = compras - estornos. Sem o estorno no cálculo, daria diferença de 123,99.
    linhas = [
        LinhaFatura(data=date(2026, 10, 6), nome_original="x", nome="Shopee *Toysstation",
                    parcela=1, total=2, valor_cents=12399),
        LinhaFatura(data=date(2026, 10, 10), nome_original="y", nome="Mercado",
                    parcela=2, total=3, valor_cents=5000),
    ]
    estornos = ler_estornos(CSV)
    assert diferenca_total(linhas, 5000, estornos=estornos) == 0
    assert diferenca_total(linhas, 5000) == -12399
