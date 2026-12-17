"""Parcela dividida: parte fixa por mês paga por terceiro, dentro de uma compra sua."""

from datetime import date

import pytest
from sqlmodel import select

from app.models import Account, FaturaCartao, FaturaItem, InstallmentPlan, Transaction
from app.services.cartoes import terceiro_previsto
from ofx_fixtures import csv_para_ofx, ler_descontos, ler_fatura_completa
from app.services.importacao import _dividido_do_grupo, gravar, montar_previa, sem_pessoa
from app.services.parcelados import converter_para_receber, delete_plan, schedule_summaries
from app.services.util import current_month

VENC = date.fromisoformat(current_month() + "-10")
TOTAL = 30000  # total digitado da fatura (cobre a parcela de 300,00)


@pytest.fixture(autouse=True)
def cartao_com_vencimento(session):
    # A fatura exige o cartão com dia de vencimento cadastrado
    session.add(Account(name="Nubank", type="cartao", dia_pagamento=5))
    session.commit()


def linha(titulo: str, valor: str, data: date = VENC) -> str:
    return f'{data.isoformat()},{titulo},"{valor}"'


def fatura(*linhas: str) -> bytes:
    return ("date,title,amount\n" + "\n".join(linhas) + "\n").encode()


def itens_da_previa(session, csv: bytes, dividido: int = 0, pessoa: str = "", terceiro: bool = False):
    """Simula o que a prévia manda: cada linha com os campos do formulário."""
    previa = montar_previa(session, ler_fatura_completa(csv), "Nubank", VENC, ler_descontos(csv))
    itens = []
    for p in previa:
        itens.append(
            {
                "linha": p["linha"],
                "status": p["status"],
                "incluir": p["incluir"] or terceiro,
                "terceiro": terceiro,
                "dividido_cents": dividido,
                "pessoa": pessoa,
                "atualizar": False,
                "nome": p["nome"],
                "categorias": "",
                "plano_id": p["plano_id"],
                "grupo": p["grupo"],
                "desconto_cents": p["desconto_cents"],
            }
        )
    return itens


def _cartao(session) -> Account:
    return session.exec(select(Account).where(Account.name == "Nubank")).one()


def _planos(session):
    return session.exec(select(InstallmentPlan).order_by(InstallmentPlan.id)).all()


def test_parte_de_terceiro_cria_plano_a_receber_e_separa_a_fatura(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    itens = itens_da_previa(session, csv, dividido=10000, pessoa="Ana")
    gravar(session, "Nubank", VENC, itens, total_cents=TOTAL)

    pagar, receber = _planos(session)
    assert pagar.tipo == "pagar" and pagar.dividido_cents == 10000
    assert receber.tipo == "receber" and receber.dividido_de_id == pagar.id
    assert receber.installment_cents == 10000 and receber.pessoa == "Ana"
    assert receber.parcela_inicial == 3
    assert receber.cartao_origem_id == pagar.account_id

    fat = session.exec(select(FaturaCartao)).one()
    assert fat.terceiro_cents == 10000 and fat.liquido_cents == 20000
    destinos = sorted((i.destino, i.valor_cents) for i in session.exec(select(FaturaItem)).all())
    assert destinos == [("sua", 20000), ("terceiro", 10000)]

    # A parcela a receber cai no mês da fatura e aparece como previsão de terceiro
    tx = session.exec(
        select(Transaction).where(Transaction.installment_plan_id == receber.id, Transaction.installment_n == 3)
    ).one()
    assert tx.amount_cents == 10000 and tx.reembolso is True and tx.due_date == VENC
    assert terceiro_previsto(session, _cartao(session), current_month()) == (10000, "Ana")


def test_reimportar_compra_dividida_nao_duplica(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=10000, pessoa="Ana"), total_cents=TOTAL)

    # Mesmo CSV de novo, com a parte marcada outra vez: nada novo
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=10000, pessoa="Ana"), total_cents=TOTAL)

    assert len(_planos(session)) == 2
    assert len(session.exec(select(FaturaItem)).all()) == 2
    assert session.exec(select(FaturaCartao)).one().terceiro_cents == 10000


def test_divide_compra_ja_cadastrada_sem_duplicar_a_linha_do_mes(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    # Primeiro a compra entra sem fatura (só o plano, como uma importação anterior)
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv))
    assert len(_planos(session)) == 1

    # Depois a parte de terceiro é marcada, com a fatura deste mês
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=10000, pessoa="Ana"), total_cents=TOTAL)

    pagar, receber = _planos(session)
    assert pagar.dividido_cents == 10000 and receber.parcela_inicial == 3
    fat = session.exec(select(FaturaCartao)).one()
    assert fat.terceiro_cents == 10000 and fat.liquido_cents == 20000
    assert len(session.exec(select(FaturaItem)).all()) == 2


def test_excluir_plano_apaga_a_parte_de_terceiro(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=10000, pessoa="Ana"), total_cents=TOTAL)
    pagar = session.exec(select(InstallmentPlan).where(InstallmentPlan.tipo == "pagar")).one()

    delete_plan(session, pagar)
    session.commit()

    assert session.exec(select(InstallmentPlan)).all() == []
    # Nenhuma parcela de plano sobrou (a despesa da fatura continua, é outro lançamento)
    assert session.exec(select(Transaction).where(Transaction.installment_plan_id.is_not(None))).all() == []


def test_parcela_dividida_nao_vira_a_receber_inteira(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=10000, pessoa="Ana"), total_cents=TOTAL)
    pagar = session.exec(select(InstallmentPlan).where(InstallmentPlan.tipo == "pagar")).one()

    with pytest.raises(ValueError, match="parte de terceiro"):
        converter_para_receber(session, pagar, "Ana", pagar.account_id, 3)


def test_valor_dividido_maior_ou_igual_a_parcela_e_recusado(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    with pytest.raises(ValueError, match="menor que a parcela"):
        gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=30000, pessoa="Ana"), total_cents=TOTAL)
    assert _planos(session) == []


def test_de_outra_pessoa_com_valor_vira_parte_fixa(session):
    # "De outra pessoa" + valor: só a parte é dele, e a parcela continua sendo sua
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    itens = itens_da_previa(session, csv, dividido=10000, pessoa="Ana", terceiro=True)
    assert _dividido_do_grupo(itens) == 10000
    gravar(session, "Nubank", VENC, itens, total_cents=TOTAL)
    pagar, receber = _planos(session)
    assert pagar.tipo == "pagar" and receber.tipo == "receber" and receber.installment_cents == 10000


def test_de_outra_pessoa_sem_valor_continua_sendo_a_compra_toda(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, pessoa="Ana", terceiro=True), total_cents=TOTAL)
    plano = session.exec(select(InstallmentPlan)).one()
    assert plano.tipo == "receber" and plano.dividido_cents == 0


def test_valores_diferentes_entre_parcelas_sao_recusados(session):
    csv = fatura(
        linha("Loja Teste - Parcela 3/10", "300,00"),
        linha("Loja Teste - Parcela 4/10", "300,00"),
    )
    itens = itens_da_previa(session, csv, dividido=10000, pessoa="Ana")
    itens[1]["dividido_cents"] = 5000
    with pytest.raises(ValueError, match="valores diferentes"):
        _dividido_do_grupo(itens)


def test_sem_quem_paga_a_parte_a_prévia_pede_o_nome(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    itens = itens_da_previa(session, csv, dividido=10000, pessoa="")
    assert len(sem_pessoa(itens)) == 1


class _Formulario(dict):
    """Formulário enviado: só o que o navegador manda (getlist para os índices)."""

    def getlist(self, chave):
        return [self[chave]] if chave in self else []


def test_erro_na_gravacao_devolve_a_previa_com_o_que_foi_digitado(session):
    from app.routers.importacao import _aplicar_formulario, _contexto_previa

    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    ctx = _contexto_previa(session, csv_para_ofx(csv), "Nubank", VENC, TOTAL, None, None)
    assert "Loja Teste" in ctx["arquivo_texto"]

    form = _Formulario({
        "indices": "0",
        "incluir_0": "on",
        "nome_0": "Nome que eu digitei",
        "pessoa_0": "Ana",
        "categorias_0": "mercado",
        "dividido_0": "100,00",
    })
    _aplicar_formulario(ctx["previa"], form)
    r = ctx["previa"][0]
    assert r["nome"] == "Nome que eu digitei"
    assert r["pessoa"] == "Ana"
    assert r["categorias"] == "mercado"
    assert r["dividido_txt"] == "100,00"
    assert r["incluir"] is True


def test_nome_so_com_separador_conta_como_sem_nome(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    itens = itens_da_previa(session, csv, dividido=10000, pessoa=",")
    assert len(sem_pessoa(itens)) == 1


def test_remover_a_parte_de_terceiro_da_compra_dividida_nao_pede_nome(session):
    from app.routers.cartoes import _manual_da_fatura
    from app.services.cartoes import aplicar_edicoes, lancar_fatura

    csv = fatura(linha("Loja Teste", "300,00"))  # à vista: vencimento
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=10000, pessoa="Ana", terceiro=True), total_cents=TOTAL)
    cartao = _cartao(session)
    fat = session.exec(select(FaturaCartao)).one()

    # Os campos "à mão" da tela de edição não podem vir com o total de terceiro da fatura
    assert _manual_da_fatura(session, fat) == (0, "")

    terceiro = session.exec(
        select(FaturaItem).where(FaturaItem.fatura_id == fat.id, FaturaItem.destino == "terceiro")
    ).one()
    aplicar_edicoes(
        session,
        cartao,
        fat,
        [{"id": terceiro.id, "remover": True, "descricao": "", "destino": "terceiro", "pessoa": "Ana", "categorias": ""}],
    )
    # Salvar a tela com os campos "à mão" em branco
    lancar_fatura(session, cartao, fat.referencia, TOTAL, 0, "")
    session.commit()

    fat = session.exec(select(FaturaCartao)).one()
    assert fat.terceiro_cents == 0 and fat.liquido_cents == TOTAL
    assert [i.destino for i in session.exec(select(FaturaItem)).all()] == ["sua"]


def test_adiantada_fica_pendente_ate_a_fatura_ser_paga(session):
    from app.services.cartoes import alternar_pagamento

    csv = fatura(
        linha("Loja Teste - Parcela 3/10", "300,00"),
        linha("Loja Teste - Parcela 4/10", "300,00"),
    )
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv), total_cents=TOTAL)
    fat = session.exec(select(FaturaCartao)).one()

    # Nada pago ainda: a fatura está pendente, e a parcela adiantada também
    pagas = session.exec(select(Transaction).where(Transaction.status == "pago")).all()
    assert [t for t in pagas if t.installment_n == 4] == []

    # Marcar a fatura como paga quita a adiantada
    despesa = session.get(Transaction, fat.tx_despesa_id)
    alternar_pagamento(session, despesa)
    session.commit()
    adiantada = session.exec(
        select(Transaction).where(Transaction.installment_n == 4)
    ).one()
    assert adiantada.status == "pago" and adiantada.paid_date is not None


def test_excluir_fatura_leva_os_parcelados_que_ela_criou(session):
    from app.services.cartoes import excluir_fatura

    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=10000, pessoa="Ana"), total_cents=TOTAL)
    fat = session.exec(select(FaturaCartao)).one()

    excluir_fatura(session, fat)
    session.commit()

    assert session.exec(select(InstallmentPlan)).all() == []
    assert session.exec(select(FaturaCartao)).all() == []
    assert session.exec(select(Transaction).where(Transaction.installment_plan_id.is_not(None))).all() == []


def test_excluir_fatura_mantem_parcelado_que_ja_existia(session):
    from app.services.cartoes import excluir_fatura

    # Compra cadastrada antes, sem fatura: a fatura só a referencia
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv), total_cents=TOTAL)
    fat = session.exec(select(FaturaCartao)).one()

    excluir_fatura(session, fat)
    session.commit()

    assert len(session.exec(select(InstallmentPlan)).all()) == 1


def test_compra_existente_virada_a_receber_usa_o_nome_da_previa(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv))
    itens = itens_da_previa(session, csv, pessoa="Ana", terceiro=True)
    for it in itens:
        it["nome"] = "Nome novo"
    gravar(session, "Nubank", VENC, itens, total_cents=TOTAL)
    assert session.exec(select(InstallmentPlan)).one().description == "Nome novo"


def test_divisao_de_compra_existente_usa_o_nome_da_previa(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv))
    itens = itens_da_previa(session, csv, dividido=10000, pessoa="Ana")
    for it in itens:
        it["nome"] = "Nome novo"
    gravar(session, "Nubank", VENC, itens, total_cents=TOTAL)
    pagar, receber = _planos(session)
    assert pagar.description == "Nome novo"
    assert receber.description == "Nome novo"


def test_compra_nova_usa_o_nome_editado_mesmo_que_so_numa_parcela(session):
    csv = fatura(
        linha("Loja Teste - Parcela 3/10", "300,00"),
        linha("Loja Teste - Parcela 4/10", "300,00"),
    )
    itens = itens_da_previa(session, csv)
    itens[1]["nome"] = "Nome novo"  # só a segunda parcela foi editada
    gravar(session, "Nubank", VENC, itens)
    assert session.exec(select(InstallmentPlan)).one().description == "Nome novo"


def test_a_receber_de_fatura_passada_aparece_no_inicio(session):
    from app.services.parcelados import generate_installments
    from app.services.util import add_months

    anterior = date.fromisoformat(add_months(current_month(), -1) + "-10")
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00", anterior))
    gravar(session, "Nubank", anterior, itens_da_previa(session, csv, dividido=10000, pessoa="Ana"), total_cents=TOTAL)
    generate_installments(session)

    receber = session.exec(select(InstallmentPlan).where(InstallmentPlan.tipo == "receber")).one()
    parcelas = session.exec(select(Transaction).where(Transaction.installment_plan_id == receber.id)).all()
    # A parcela da fatura (mês passado) entra no Início, e não só o mês atual em diante
    assert any(t.installment_n == 3 and t.due_date.month == anterior.month for t in parcelas)


def _dividida_na_fatura(session, dividido: int = 10000) -> FaturaCartao:
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=dividido, pessoa="Ana"), total_cents=TOTAL)
    return session.exec(select(FaturaCartao)).one()


def _item_da_fatura_com_destino(session, fat: FaturaCartao, destino: str) -> FaturaItem:
    return session.exec(
        select(FaturaItem).where(FaturaItem.fatura_id == fat.id, FaturaItem.destino == destino)
    ).one()


def _pagar(session) -> InstallmentPlan:
    return session.exec(select(InstallmentPlan).where(InstallmentPlan.tipo == "pagar")).one()


def test_remover_compra_dividida_pela_fatura_apaga_as_duas_partes(session):
    from app.services.cartoes import aplicar_edicoes

    fat = _dividida_na_fatura(session)
    sua = _item_da_fatura_com_destino(session, fat, "sua")
    terceiro = _item_da_fatura_com_destino(session, fat, "terceiro")
    # A tela marca as duas partes; a segunda já sai com a primeira e é ignorada
    aplicar_edicoes(
        session,
        _cartao(session),
        fat,
        [
            {"id": sua.id, "remover": True, "descricao": "", "destino": "sua", "pessoa": "", "categorias": ""},
            {"id": terceiro.id, "remover": True, "descricao": "", "destino": "terceiro", "pessoa": "Ana", "categorias": ""},
        ],
    )
    session.commit()

    assert _planos(session) == []
    assert session.exec(select(FaturaItem)).all() == []
    fat = session.exec(select(FaturaCartao)).one()
    assert fat.terceiro_cents == 0 and fat.liquido_cents == TOTAL


def test_remover_parcelado_sem_divisao_apaga_o_parcelado_inteiro(session):
    from app.services.cartoes import aplicar_edicoes

    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv), total_cents=TOTAL)
    fat = session.exec(select(FaturaCartao)).one()
    item = session.exec(select(FaturaItem).where(FaturaItem.fatura_id == fat.id)).one()
    assert item.kind == "parcelado"

    aplicar_edicoes(
        session,
        _cartao(session),
        fat,
        [{"id": item.id, "remover": True, "descricao": "", "destino": "sua", "pessoa": "", "categorias": ""}],
    )
    session.commit()

    assert _planos(session) == []
    assert session.exec(select(FaturaItem)).all() == []


def test_apagar_parcelado_pelo_parcelados_tira_as_compras_da_fatura(session):
    from app.services.cartoes import apagar_parcelado

    fat = _dividida_na_fatura(session)
    apagar_parcelado(session, _pagar(session))
    session.commit()

    assert _planos(session) == []
    assert session.exec(select(FaturaItem)).all() == []
    fat = session.exec(select(FaturaCartao)).one()
    assert fat.terceiro_cents == 0 and fat.liquido_cents == TOTAL


def test_apagar_parcelado_recusa_fatura_paga(session):
    from app.services.cartoes import apagar_parcelado

    fat = _dividida_na_fatura(session)
    despesa = session.get(Transaction, fat.tx_despesa_id)
    despesa.status = "pago"
    session.add(despesa)
    session.commit()

    with pytest.raises(ValueError, match="já está paga"):
        apagar_parcelado(session, _pagar(session))
    assert len(_planos(session)) == 2
    assert len(session.exec(select(FaturaItem)).all()) == 2


def test_editar_divisao_muda_a_parte_nas_faturas(session):
    from app.services.cartoes import recalcular
    from app.services.parcelados import editar_divisao

    fat = _dividida_na_fatura(session)
    pagar = _pagar(session)
    afetadas = editar_divisao(session, pagar, "Loja Teste", pagar.installment_cents, 12000, pagar.due_day, "")
    recalcular(session, _cartao(session), fat)
    session.commit()

    assert afetadas == {fat.id}
    receber = session.exec(select(InstallmentPlan).where(InstallmentPlan.tipo == "receber")).one()
    assert pagar.dividido_cents == 12000 and receber.installment_cents == 12000
    destinos = sorted((i.destino, i.valor_cents) for i in session.exec(select(FaturaItem)).all())
    assert destinos == [("sua", 18000), ("terceiro", 12000)]
    fat = session.exec(select(FaturaCartao)).one()
    assert fat.terceiro_cents == 12000 and fat.liquido_cents == TOTAL - 12000


def test_editar_divisao_recusa_parte_igual_ou_maior_que_a_parcela(session):
    from app.services.parcelados import editar_divisao

    _dividida_na_fatura(session)
    pagar = _pagar(session)
    with pytest.raises(ValueError, match="menor que a parcela"):
        editar_divisao(session, pagar, "Loja Teste", pagar.installment_cents, pagar.installment_cents, pagar.due_day, "")


def test_parte_de_terceiro_editada_na_fatura_vale_para_o_parcelado(session):
    from app.services.cartoes import aplicar_edicoes

    fat = _dividida_na_fatura(session)
    sua = _item_da_fatura_com_destino(session, fat, "sua")
    terceiro = _item_da_fatura_com_destino(session, fat, "terceiro")
    aplicar_edicoes(
        session,
        _cartao(session),
        fat,
        [
            {"id": sua.id, "remover": False, "descricao": "Loja Teste", "destino": "sua", "pessoa": "", "categorias": ""},
            {
                "id": terceiro.id,
                "remover": False,
                "descricao": "Loja Teste",
                "destino": "terceiro",
                "pessoa": "Ana",
                "categorias": "",
                "dividido": 12000,
            },
        ],
    )
    session.commit()

    pagar = _pagar(session)
    receber = session.exec(select(InstallmentPlan).where(InstallmentPlan.tipo == "receber")).one()
    assert pagar.dividido_cents == 12000 and receber.installment_cents == 12000
    destinos = sorted((i.destino, i.valor_cents) for i in session.exec(select(FaturaItem)).all())
    assert destinos == [("sua", 18000), ("terceiro", 12000)]


def test_parte_de_terceiro_sem_mudar_o_valor_nao_altera_o_parcelado(session):
    from app.services.cartoes import aplicar_edicoes

    fat = _dividida_na_fatura(session)
    terceiro = _item_da_fatura_com_destino(session, fat, "terceiro")
    sua = _item_da_fatura_com_destino(session, fat, "sua")
    aplicar_edicoes(
        session,
        _cartao(session),
        fat,
        [
            {"id": sua.id, "remover": False, "descricao": "Loja Teste", "destino": "sua", "pessoa": "", "categorias": ""},
            {
                "id": terceiro.id,
                "remover": False,
                "descricao": "Loja Teste",
                "destino": "terceiro",
                "pessoa": "Ana",
                "categorias": "",
                "dividido": 10000,
            },
        ],
    )
    session.commit()

    assert _pagar(session).dividido_cents == 10000
    destinos = sorted((i.destino, i.valor_cents) for i in session.exec(select(FaturaItem)).all())
    assert destinos == [("sua", 20000), ("terceiro", 10000)]


def test_terceiro_a_mao_tem_nome_mes_e_cartao(session):
    from app.services.cartoes import lancar_fatura
    from app.services.util import mes_curto

    ref = current_month()
    lancar_fatura(session, _cartao(session), ref, TOTAL, 5000, "arlete")
    session.commit()

    esperado = f"Arlete · fatura {mes_curto(ref)} · Nubank"
    item = session.exec(select(FaturaItem).where(FaturaItem.kind == "manual")).one()
    assert item.descricao == esperado
    reembolso = session.exec(select(Transaction).where(Transaction.reembolso.is_(True))).one()
    assert reembolso.description == esperado


def test_fatura_fica_na_categoria_do_cartao(session):
    from app.models import Tag, TransactionTag
    from app.services.cartoes import lancar_fatura

    ref = current_month()
    lancar_fatura(session, _cartao(session), ref, TOTAL, 0, "")
    session.commit()

    despesa = session.exec(select(Transaction).where(Transaction.kind == "despesa")).one()
    nomes = [
        session.get(Tag, l.tag_id).name
        for l in session.exec(select(TransactionTag).where(TransactionTag.transaction_id == despesa.id)).all()
    ]
    assert nomes == ["nubank"]


def test_saldo_do_parcelado_dividido_conta_so_a_sua_parte(session):
    # Parcela cheia de 300,00 com 100,00 de terceiro: o saldo seu usa 200,00 por parcela,
    # mas as linhas continuam com a parcela cheia (o que o banco cobra)
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv, dividido=10000, pessoa="Ana"), total_cents=TOTAL)

    resumo = schedule_summaries(session)
    plano = next(p for p in resumo["plans"] if p["tipo"] == "pagar")
    assert plano["parcela"] == 20000 and plano["parcela_total"] == 30000
    assert plano["de_terceiro"] == 10000 and plano["parte_sua"] == 20000
    assert all(r["valor"] == 20000 and r["valor_total"] == 30000 for r in plano["rows"])
    pendentes = sum(1 for r in plano["rows"] if r["status"] not in ("pago", "passada"))
    assert plano["saldo"] == pendentes * 20000
    assert resumo["saldo_total"] == pendentes * 20000


def test_compra_sem_terceiro_mantem_saldo_cheio(session):
    csv = fatura(linha("Loja Teste - Parcela 3/10", "300,00"))
    gravar(session, "Nubank", VENC, itens_da_previa(session, csv), total_cents=TOTAL)

    plano = next(p for p in schedule_summaries(session)["plans"] if p["tipo"] == "pagar")
    assert plano["de_terceiro"] == 0 and plano["parte_sua"] == 30000
    pendentes = sum(1 for r in plano["rows"] if r["status"] not in ("pago", "passada"))
    assert plano["saldo"] == pendentes * 30000
