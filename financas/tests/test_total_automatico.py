from ofx_fixtures import ler_descontos, ler_estornos, ler_fatura_completa
from app.services.importacao import total_do_arquivo

CSV = (
    "date,title,amount\n"
    '2026-11-02,Mercado - Parcela 1/3,"100,00"\n'
    '2026-11-03,Farmacia,"50,00"\n'
    '2026-11-04,Pagamento recebido,"-500,00"\n'
    '2026-11-05,"Estorno de ""Farmacia"" (Loja)","-20,00"\n'
    '2026-11-06,Desconto Antecipação Mercado,"- 3,00"\n'
).encode()


def test_total_soma_compras_e_desconta_estornos_e_descontos():
    total = total_do_arquivo(ler_fatura_completa(CSV), ler_descontos(CSV), ler_estornos(CSV))
    assert total == 12700  # 100 + 50 - 20 - 3


def test_pagamento_recebido_nao_entra_no_total():
    compras = ler_fatura_completa(CSV)
    assert all("Pagamento" not in l.nome_original for l in compras)
    assert total_do_arquivo(compras) == 15000  # só as compras, sem descontar nada


def test_estorno_nao_vira_compra_mas_diminui_o_total():
    compras = ler_fatura_completa(CSV)
    assert all("Estorno" not in l.nome_original for l in compras)
    estornos = ler_estornos(CSV)
    assert total_do_arquivo(compras, estornos=estornos) == 13000  # 15000 - 2000


def test_pagamento_com_outro_nome_nao_e_ignorado():
    # Só "Pagamento recebido" é ignorado; outras compras com a palavra entram normalmente
    csv = (
        "date,title,amount\n"
        '2026-11-02,Pagamento de conta da loja,"80,00"\n'
    ).encode()
    assert [l.nome for l in ler_fatura_completa(csv)] == ["Pagamento de conta da loja"]
