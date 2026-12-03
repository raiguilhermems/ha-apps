"""Parcelas adiantadas e descontos da fatura: compra nova, compra já cadastrada, reimportação."""

from datetime import date

from sqlmodel import select

from app.models import DescontoAntecipacao, FaturaItem, InstallmentPlan, Transaction
from app.services.fatura_nubank import ler_descontos, ler_fatura_completa
from app.services.importacao import analisar_fatura, diferenca_total, gravar, montar_previa, secoes_previa
from app.services.parcelados import delete_plan
from app.services.util import add_months, current_month

# Vencimento no mês atual: a parcela do mês da fatura é a do mês de hoje
VENC = date.fromisoformat(current_month() + "-10")
VENC_ANTERIOR = date.fromisoformat(add_months(current_month(), -1) + "-10")


def linha(titulo: str, valor: str, data: date = VENC) -> str:
    return f'{data.isoformat()},{titulo},"{valor}"'


def fatura(*linhas: str) -> bytes:
    return ("date,title,amount\n" + "\n".join(linhas) + "\n").encode()


def aceitar(previa):
    return [
        {
            "linha": p["linha"],
            "status": p["status"],
            "incluir": p["incluir"],
            "terceiro": False,
            "pessoa": "",
            "atualizar": False,
            "nome": p["nome"],
            "categorias": "",
            "plano_id": p["plano_id"],
            "grupo": p["grupo"],
            "desconto_cents": p["desconto_cents"],
        }
        for p in previa
    ]


def _txs(session, plano):
    return {
        t.installment_n: t
        for t in session.exec(
            select(Transaction).where(Transaction.installment_plan_id == plano.id)
        ).all()
    }


def test_ler_descontos_le_so_a_linha_de_desconto():
    csv = fatura(
        linha("Electrolux Electrolux- - Parcela 10/10", "390,65"),
        linha("Desconto Antecipação Electrolux Electrolux-", "- 3,26"),
        linha("Pagamento recebido", "-500,00"),
    )
    descontos = ler_descontos(csv)
    assert len(descontos) == 1
    assert descontos[0].nome == "Electrolux Electrolux-"
    assert descontos[0].valor_cents == 326
    # A linha de desconto não entra nas compras
    assert [l.valor_cents for l in ler_fatura_completa(csv)] == [39065]


def test_diferenca_desconta_os_descontos():
    csv = fatura(
        linha("Loja Teste - Parcela 4/10", "100,00"),
        linha("Desconto Antecipação Loja Teste", "- 9,00"),
    )
    linhas = ler_fatura_completa(csv)
    descontos = ler_descontos(csv)
    assert diferenca_total(linhas, 9100, descontos) == 0
    assert diferenca_total(linhas, 10000, descontos) == 900
    assert diferenca_total(linhas, 9100) == -900  # sem descontos, o aviso apareceria


def test_compra_nova_com_adiantamentos_vira_um_plano_so(session):
    csv = fatura(
        linha("Loja Teste - Parcela 4/10", "249,90"),
        linha("Loja Teste - Parcela 5/10", "249,90"),
        linha("Loja Teste - Parcela 6/10", "249,90"),
        linha("Desconto Antecipação Loja Teste", "- 50,00"),
    )
    previa = montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC, ler_descontos(csv))
    assert [p["status"] for p in previa] == ["nova_adiantada"] * 3

    gravar(session, "Nubank", VENC, aceitar(previa))

    planos = session.exec(select(InstallmentPlan)).all()
    assert len(planos) == 1
    txs = _txs(session, planos[0])
    # Adiantadas ficam pendentes até a fatura ser paga
    assert txs[4].status == "pendente" and txs[5].status == "pendente" and txs[6].status == "pendente"
    assert txs[5].paid_date is None
    descontos = session.exec(select(DescontoAntecipacao)).all()
    assert [(d.plan_id, d.valor_cents) for d in descontos] == [(planos[0].id, 5000)]


def test_linha_unica_com_desconto_e_adiantada(session):
    csv = fatura(
        linha("Amazon - Parcela 2/2", "60,02"),
        linha("Desconto Antecipação Amazon", "- 0,50"),
    )
    previa = montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC, ler_descontos(csv))
    assert previa[0]["status"] == "nova_adiantada"

    gravar(session, "Nubank", VENC, aceitar(previa))

    plano = session.exec(select(InstallmentPlan)).one()
    assert _txs(session, plano)[2].status == "pendente"
    assert session.exec(select(DescontoAntecipacao)).one().valor_cents == 50


def test_compra_ja_cadastrada_quita_so_as_adiantadas(session):
    # Mês anterior: a parcela 3/10 entra normalmente
    anterior = fatura(linha("Loja Teste - Parcela 3/10", "100,00", VENC_ANTERIOR))
    gravar(
        session,
        "Nubank",
        VENC_ANTERIOR,
        aceitar(montar_previa(session, ler_fatura_completa(anterior), "Nubank", VENC_ANTERIOR)),
    )
    plano = session.exec(select(InstallmentPlan)).one()

    # Este mês: a parcela do mês (4/10) está na fatura, e a 6/10 foi adiantada
    atual = fatura(
        linha("Loja Teste - Parcela 4/10", "100,00"),
        linha("Loja Teste - Parcela 6/10", "100,00"),
        linha("Desconto Antecipação Loja Teste", "- 4,00"),
    )
    previa = montar_previa(session, ler_fatura_completa(atual), "Nubank", VENC, ler_descontos(atual))
    assert [p["status"] for p in previa] == ["existente", "adiantada"]
    assert previa[0]["incluir"] is False and previa[1]["incluir"] is True

    gravar(session, "Nubank", VENC, aceitar(previa))

    txs = _txs(session, plano)
    assert txs[4].status == "pendente"
    assert txs[5].status == "pendente"
    assert txs[6].status == "pendente"
    assert session.exec(select(DescontoAntecipacao)).one().valor_cents == 400
    assert len(session.exec(select(InstallmentPlan)).all()) == 1


def test_reimportar_a_mesma_fatura_nao_duplica(session):
    from app.models import Account

    # A fatura exige o cartão com dia de vencimento cadastrado
    session.add(Account(name="Nubank", type="cartao", dia_pagamento=5))
    session.commit()
    csv = fatura(
        linha("Loja Teste - Parcela 4/10", "249,90"),
        linha("Loja Teste - Parcela 6/10", "249,90"),
        linha("Desconto Antecipação Loja Teste", "- 50,00"),
    )
    gravar(
        session,
        "Nubank",
        VENC,
        aceitar(montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC, ler_descontos(csv))),
        total_cents=60000,
    )

    # A adiantada já está nesta fatura (pendente): aparece, mas desmarcada
    segunda = montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC, ler_descontos(csv))
    assert [p["status"] for p in segunda] == ["existente", "adiantada"]
    assert all(p["incluir"] is False for p in segunda)

    gravar(session, "Nubank", VENC, aceitar(segunda), total_cents=60000)
    assert len(session.exec(select(InstallmentPlan)).all()) == 1
    assert len(session.exec(select(DescontoAntecipacao)).all()) == 1
    assert len(session.exec(select(FaturaItem)).all()) == 2


def test_desconto_sem_compra_unica_nao_e_vinculado(session):
    csv = fatura(
        linha("Loja Teste - Parcela 4/10", "100,00"),
        linha("Loja Teste - Parcela 1/3", "50,00"),
        linha("Desconto Antecipação Loja Teste", "- 9,00"),
        linha("Desconto Antecipação Mercado Fantasma", "- 3,00"),
    )
    analise = analisar_fatura(
        session, ler_fatura_completa(csv), "Nubank", VENC, ler_descontos(csv)
    )
    assert len(analise["avisos"]) == 2
    assert all(p["desconto_cents"] == 0 for p in analise["previa"])

    gravar(session, "Nubank", VENC, aceitar(analise["previa"]))
    assert session.exec(select(DescontoAntecipacao)).all() == []


def test_compras_iguais_com_mesma_parcela_viram_planos_separados(session):
    csv = fatura(
        linha("Loja Teste - Parcela 1/3", "100,00"),
        linha("Loja Teste - Parcela 1/3", "100,00"),
    )
    previa = montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC)
    assert [p["status"] for p in previa] == ["nova", "nova"]

    gravar(session, "Nubank", VENC, aceitar(previa))
    assert len(session.exec(select(InstallmentPlan)).all()) == 2


def test_excluir_plano_apaga_o_desconto_dele(session):
    csv = fatura(
        linha("Loja Teste - Parcela 4/10", "249,90"),
        linha("Loja Teste - Parcela 6/10", "249,90"),
        linha("Desconto Antecipação Loja Teste", "- 50,00"),
    )
    gravar(
        session,
        "Nubank",
        VENC,
        aceitar(montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC, ler_descontos(csv))),
    )
    plano = session.exec(select(InstallmentPlan)).one()
    delete_plan(session, plano)
    session.commit()
    assert session.exec(select(DescontoAntecipacao)).all() == []


def test_sem_vencimento_nada_e_quitado(session):
    # Chamada antiga (sem vencimento): compra já cadastrada continua "existente"
    csv = fatura(linha("Loja Teste - Parcela 4/10", "100,00"))
    gravar(session, "Nubank", VENC, aceitar(montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC)))

    csv2 = fatura(linha("Loja Teste - Parcela 6/10", "100,00"))
    previa = montar_previa(session, ler_fatura_completa(csv2), "Nubank")
    assert previa[0]["status"] == "existente"
    assert previa[0]["incluir"] is False


def test_compra_existente_marcada_de_terceiro_converte_mesmo_sem_incluir(session):
    # Regressão: a linha "existente" vem desmarcada, mas marcada como de terceiro
    csv = fatura(linha("Loja Teste - Parcela 3/10", "100,00"))
    gravar(session, "Nubank", VENC, aceitar(montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC)))

    previa = montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC)
    assert previa[0]["status"] == "existente" and previa[0]["incluir"] is False
    itens = aceitar(previa)
    for item in itens:
        item["terceiro"] = True
        item["pessoa"] = "Ana"
        item["incluir"] = True
    gravar(session, "Nubank", VENC, itens)

    assert session.exec(select(InstallmentPlan)).one().tipo == "receber"


def test_secoes_separam_adiantadas_e_agrupam_por_compra(session):
    csv = fatura(
        linha("Loja Teste - Parcela 4/10", "249,90"),
        linha("Loja Teste - Parcela 6/10", "249,90"),
        linha("Loja Teste - Parcela 5/10", "249,90"),
        linha("Amazon - Parcela 2/2", "60,02"),
        linha("Desconto Antecipação Loja Teste", "- 50,00"),
        linha("Desconto Antecipação Amazon", "- 0,50"),
    )
    previa = montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC, ler_descontos(csv))
    secoes = secoes_previa(previa)

    # A parcela do mês (4/10) fica nas normais; a Amazon de parcela única com desconto é adiantada
    assert secoes["normais"] == []  # com desconto no grupo, tudo vai para Adiantadas
    nomes = [g["nome"] for g in secoes["adiantadas"]]
    assert nomes == ["Amazon", "Loja Teste"]
    loja = secoes["adiantadas"][1]
    assert [p["linha"].parcela for p in loja["linhas"]] == [4, 5, 6]  # em ordem de parcela
    assert loja["desconto_cents"] == 5000


def test_compra_nova_com_desconto_marca_a_menor_parcela_como_nova_adiantada(session):
    # Caso Ferrarini: a menor parcela (1/5) tem desconto, então não é a parcela do mês
    csv = fatura(
        linha("Ferrarini e Gomes - Parcela 1/5", "180,00"),
        linha("Ferrarini e Gomes - Parcela 3/5", "180,00"),
        linha("Desconto Antecipação Ferrarini e Gomes", "- 14,90"),
    )
    previa = montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC, ler_descontos(csv))
    assert [p["status"] for p in previa] == ["nova_adiantada", "nova_adiantada"]
    assert all(p["mostra_desconto"] is False for p in previa[1:])
    assert previa[0]["mostra_desconto"] is True


def test_terceiro_previsto_soma_parcelas_a_receber_do_cartao(session):
    from app.models import Account
    from app.services.cartoes import terceiro_previsto
    from app.services.parcelados import create_plan, generate_installments

    card = Account(name="Nubank", type="cartao", dia_pagamento=10, dia_fechamento=2)
    session.add(card)
    session.flush()
    ref = current_month()
    create_plan(session, "Loja Teste", "a_receber", "", 10000, 3, 1, ref, 10, "", tipo="receber", pessoa="ana", cartao_origem_id=card.id)
    generate_installments(session)
    session.commit()

    total, pessoa = terceiro_previsto(session, card, ref)
    assert total == 10000
    assert pessoa.lower() == "ana"
    assert terceiro_previsto(session, card, add_months(ref, -1)) == (0, "")


def test_secoes_da_fatura_separa_vencimento_parcelada_e_adiantada(session):
    from types import SimpleNamespace

    from app.models import FaturaItem
    from app.services.cartoes import secoes_da_fatura
    from app.services.parcelados import create_plan

    ref = current_month()
    plano = create_plan(session, "Loja Teste", "cartao", "Nubank", 10000, 10, 4, ref, 10, "")
    session.commit()

    def item(kind, nome_original, plan_id=None):
        return FaturaItem(
            kind=kind, descricao=nome_original, valor_cents=10000, destino="sua",
            pessoa="", categorias="", plan_id=plan_id, nome_original=nome_original,
        )

    itens = [
        item("vencimento", "Mercado"),
        item("parcelado", "Loja Teste - Parcela 4/10", plano.id),  # do mês
        item("parcelado", "Loja Teste - Parcela 6/10", plano.id),  # adiantada
        FaturaItem(  # de terceiro, à mão
            kind="manual", descricao="Ajuste", valor_cents=10000, destino="terceiro",
            pessoa="ana", categorias="", nome_original="Ajuste",
        ),
        FaturaItem(  # de terceiro, parcelado
            kind="parcelado", descricao="Outra", valor_cents=10000, destino="terceiro",
            pessoa="ana", categorias="", plan_id=plano.id, nome_original="Outra - Parcela 5/10",
        ),
    ]
    secoes = secoes_da_fatura(session, SimpleNamespace(referencia=ref), itens)
    assert [i.nome_original for i in secoes["vencimento"]] == ["Mercado"]
    assert [i.nome_original for i in secoes["parcelada"]] == ["Loja Teste - Parcela 4/10"]
    assert [i.nome_original for i in secoes["adiantada"]] == ["Loja Teste - Parcela 6/10"]
    assert [i.nome_original for i in secoes["terceiro"]] == ["Ajuste", "Outra - Parcela 5/10"]


def test_secoes_da_previa_ordenam_por_situacao_e_depois_data():
    from datetime import date
    from types import SimpleNamespace

    from app.services.importacao import secoes_previa

    def linha(dia, nome, parcelado=True):
        return SimpleNamespace(parcelado=parcelado, data=date(2026, 11, dia), nome_original=nome, parcela=1, total=3)

    def p(status, dia, nome, parcelado=True):
        return {
            "linha": linha(dia, nome, parcelado),
            "status": status,
            "grupo": None,
            "nome": nome,
            "desconto_cents": 0,
        }

    previa = [
        p("paga", 1, "A"),
        p("nova", 20, "B"),
        p("existente", 5, "C"),
        p("nova", 3, "D"),
        p("ignorada", 2, "E"),
        p("nova", 9, "F", parcelado=False),
    ]
    secoes = secoes_previa(previa)
    assert [x["nome"] for x in secoes["normais"]] == ["D", "B", "C", "A", "E"]
    assert [x["nome"] for x in secoes["avista"]] == ["F"]
