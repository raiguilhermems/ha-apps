"""Regras de categoria: correspondência, validação, prévia da importação e propagação."""

from datetime import date

import pytest
from sqlmodel import select

from app.main import app
from app.models import Account, FaturaItem, InstallmentPlan, RegraCategoria, Tag
from app.routers.categorias import delete_tag, update_tag
from app.routers.regras_categoria import atualizar_regra_route, criar_regra_route
from app.services.fatura_nubank import limpa_nome
from ofx_fixtures import ler_fatura_completa
from app.services.importacao import _com_regra, analisar_fatura, gravar, montar_previa
from app.services.regras_categoria import (
    COMECA,
    CONTEM,
    TERMINA,
    categorias_para,
    criar_regra,
    regras_ativas,
    remover_de_regras,
    renomear_em_regras,
    resultado_do_nome,
    validar_categorias,
    validar_padrao,
)

VENCIMENTO = date(2026, 11, 10)

CSV = """date,title,amount
2026-11-12,Almeida Mercados,"82,63"
2026-11-11,Loja Exemplo - Parcela 1/10,"62,09"
2026-11-10,Restaurante Teste - Parcela 1/3,"93,20"
"""


def regra(padrao: str, operador: str, categorias: str, ativa: bool = True) -> RegraCategoria:
    return RegraCategoria(padrao=padrao, operador=operador, categorias=categorias, ativa=ativa)


def cadastrar(session, padrao: str, operador: str, categorias: str) -> None:
    criar_regra(session, padrao, operador, categorias)
    session.commit()


def previa_de(session, csv: str = CSV) -> list[dict]:
    return analisar_fatura(session, ler_fatura_completa(csv.encode()), "Nubank", VENCIMENTO)["previa"]


# --- Correspondência ---------------------------------------------------------------


def test_compara_ignorando_maiusculas_e_acentos():
    regras = [regra("AÇAÍ", CONTEM, "lazer")]
    assert categorias_para("açaí do bairro", regras) == "lazer"
    assert categorias_para("ACAI DO BAIRRO", regras) == "lazer"


def test_espacos_extras_nao_atrapalham():
    regras = [regra("  almeida   mercados ", CONTEM, "mercado")]
    assert categorias_para("Almeida Mercados", regras) == "mercado"


def test_operador_contem():
    regras = [regra("mercado", CONTEM, "mercado")]
    assert categorias_para("Super Mercado X", regras) == "mercado"
    assert categorias_para("Padaria", regras) == ""


def test_operador_comeca_com():
    regras = [regra("super", COMECA, "mercado")]
    assert categorias_para("Super X", regras) == "mercado"
    assert categorias_para("X Super", regras) == ""


def test_operador_termina_com():
    regras = [regra("x", TERMINA, "mercado")]
    assert categorias_para("Super X", regras) == "mercado"
    assert categorias_para("X Super", regras) == ""


def test_regra_pausada_nao_casa():
    regras = [regra("mercado", CONTEM, "mercado", ativa=False)]
    assert categorias_para("Super Mercado", regras) == ""
    assert resultado_do_nome("Super Mercado", regras) == {"regras": [], "categorias": ""}


def test_regras_que_casam_somam_categorias_sem_repetir():
    regras = [
        regra("mercado", CONTEM, "mercado, casa"),
        regra("super", COMECA, "casa, lazer"),
    ]
    assert categorias_para("Super Mercado", regras) == "mercado, casa, lazer"


def test_teste_mostra_regras_que_casam():
    regras = [regra("mercado", CONTEM, "mercado"), regra("padaria", CONTEM, "lazer")]
    resultado = resultado_do_nome("Super Mercado", regras)
    assert [r.padrao for r in resultado["regras"]] == ["mercado"]
    assert resultado["categorias"] == "mercado"


# --- Validação ---------------------------------------------------------------------


def test_padrao_curto_e_recusado():
    with pytest.raises(ValueError):
        validar_padrao("a", CONTEM)
    with pytest.raises(ValueError):
        validar_padrao("   ", CONTEM)


def test_padrao_de_duas_letras_e_aceito():
    assert validar_padrao("ab", CONTEM) == "ab"


def test_operador_invalido_e_recusado():
    with pytest.raises(ValueError):
        validar_padrao("mercado", "igual")


def test_categoria_nova_e_criada_como_categoria_comum(session):
    validar_categorias(session, "mercado, casa")
    session.commit()
    tags = {t.name: t.kind for t in session.exec(select(Tag)).all()}
    assert tags == {"mercado": "categoria", "casa": "categoria"}


def test_regra_nao_aceita_pessoa(session):
    session.add(Tag(name="ana", kind="pessoa"))
    session.commit()
    with pytest.raises(ValueError, match="pessoa"):
        validar_categorias(session, "ana")


def test_regra_nao_aceita_categoria_de_recorrencia(session):
    session.add(Tag(name="aluguel", kind="recorrente"))
    session.commit()
    with pytest.raises(ValueError, match="recorrência"):
        validar_categorias(session, "aluguel")


def test_regra_nao_aceita_cartao(session):
    session.add(Account(name="Nubank", type="cartao", dia_pagamento=10, dia_fechamento=3))
    session.commit()
    with pytest.raises(ValueError, match="cartão"):
        validar_categorias(session, "nubank")


def test_erro_em_uma_categoria_nao_cria_as_outras(session):
    session.add(Tag(name="ana", kind="pessoa"))
    session.commit()
    with pytest.raises(ValueError):
        validar_categorias(session, "mercado, ana")
    session.rollback()
    assert session.exec(select(Tag).where(Tag.name == "mercado")).first() is None


def test_padrao_repetido_gera_aviso_mas_salva(session):
    cadastrar(session, "mercado", CONTEM, "mercado")
    aviso = criar_regra(session, "Mercado", CONTEM, "casa")
    session.commit()
    assert aviso is not None
    assert len(regras_ativas(session)) == 2


def test_operador_diferente_nao_gera_aviso(session):
    cadastrar(session, "mercado", CONTEM, "mercado")
    assert criar_regra(session, "mercado", COMECA, "casa") is None


# --- Prévia da importação ----------------------------------------------------------


def test_previa_preenche_compra_nova_avista_e_parcelada(session):
    cadastrar(session, "almeida", CONTEM, "mercado")
    cadastrar(session, "loja exemplo", COMECA, "lazer")
    previa = previa_de(session)
    assert previa[0]["status"] == "nova"
    assert previa[0]["categorias"] == "mercado"
    assert previa[1]["status"] == "nova"
    assert previa[1]["categorias"] == "lazer"
    assert previa[2].get("categorias", "") == ""


def test_previa_usa_nome_limpo_sem_parcela(session):
    cadastrar(session, "loja exemplo", CONTEM, "lazer")
    previa = previa_de(session)
    assert previa[1]["linha"].nome == "Loja Exemplo"
    assert previa[1]["categorias"] == "lazer"


def test_previa_sem_regra_fica_vazia(session):
    previa = previa_de(session)
    assert all(not p.get("categorias") for p in previa)


def test_regra_pausada_nao_entra_na_previa(session):
    cadastrar(session, "almeida", CONTEM, "mercado")
    regra_salva = session.exec(select(RegraCategoria)).first()
    regra_salva.ativa = False
    session.add(regra_salva)
    session.commit()
    assert previa_de(session)[0].get("categorias", "") == ""


def test_regra_so_preenche_campo_vazio():
    item = {"linha": ler_fatura_completa(CSV.encode())[0], "status": "nova", "categorias": "lazer"}
    _com_regra(item, [regra("almeida", CONTEM, "mercado")])
    assert item["categorias"] == "lazer"


@pytest.mark.parametrize("status", ["adiantada", "paga", "ignorada"])
def test_regra_nao_muda_compra_adiantada_paga_ou_ignorada(status):
    item = {"linha": ler_fatura_completa(CSV.encode())[0], "status": status}
    _com_regra(item, [regra("almeida", CONTEM, "mercado")])
    assert "categorias" not in item


CSV_PARCELADO = """date,title,amount
2026-11-11,Loja Exemplo - Parcela 1/10,"62,09"
"""

CSV_AVISTA = """date,title,amount
2026-11-12,Almeida Mercados,"82,63"
"""


def aceitar_com_categorias(previa):
    """Como a tela de confirmação: leva para a gravação o que está na prévia, categorias inclusive."""
    return [
        {
            "linha": p["linha"],
            "status": p["status"],
            "incluir": p["incluir"],
            "atualizar": False,
            "nome": limpa_nome(p["linha"].nome_original),
            "categorias": p.get("categorias", ""),
            "plano_id": p["plano_id"],
        }
        for p in previa
    ]


def test_parcelado_ja_cadastrado_sem_categoria_recebe_a_regra(session):
    linhas = ler_fatura_completa(CSV_PARCELADO.encode())
    gravar(session, "Nubank", VENCIMENTO, aceitar_com_categorias(montar_previa(session, linhas, "Nubank", VENCIMENTO)))
    session.commit()
    cadastrar(session, "loja exemplo", CONTEM, "lazer")

    previa = montar_previa(session, linhas, "Nubank", VENCIMENTO)
    assert previa[0]["status"] == "existente"
    assert previa[0]["categorias"] == "lazer"

    gravar(session, "Nubank", VENCIMENTO, aceitar_com_categorias(previa))
    session.commit()
    assert "lazer" in session.exec(select(InstallmentPlan)).first().tags_text


def test_parcelado_ja_cadastrado_mantem_categoria_preenchida(session):
    linhas = ler_fatura_completa(CSV_PARCELADO.encode())
    previa = montar_previa(session, linhas, "Nubank", VENCIMENTO)
    for p in previa:
        p["categorias"] = "mercado"
    gravar(session, "Nubank", VENCIMENTO, aceitar_com_categorias(previa))
    session.commit()
    cadastrar(session, "loja exemplo", CONTEM, "lazer")

    assert montar_previa(session, linhas, "Nubank", VENCIMENTO)[0]["categorias"] == "mercado"


def cartao_completo(session):
    """Lançar a fatura exige o cartão com vencimento cadastrado."""
    session.add(Account(name="Nubank", type="cartao", dia_pagamento=10, dia_fechamento=3))
    session.commit()


def test_compra_avista_ja_lancada_sem_categoria_recebe_a_regra(session):
    cartao_completo(session)
    linhas = ler_fatura_completa(CSV_AVISTA.encode())
    gravar(
        session,
        "Nubank",
        VENCIMENTO,
        aceitar_com_categorias(montar_previa(session, linhas, "Nubank", VENCIMENTO)),
        total_cents=8263,
    )
    session.commit()
    cadastrar(session, "almeida", CONTEM, "mercado")

    previa = montar_previa(session, linhas, "Nubank", VENCIMENTO)
    assert previa[0]["status"] == "registrada"
    assert previa[0]["categorias"] == "mercado"

    gravar(session, "Nubank", VENCIMENTO, aceitar_com_categorias(previa), total_cents=8263)
    session.commit()
    item = session.exec(select(FaturaItem).where(FaturaItem.nome_original == "Almeida Mercados")).first()
    assert item.categorias == "mercado"


def test_compra_avista_ja_lancada_com_categoria_nao_muda(session):
    cartao_completo(session)
    linhas = ler_fatura_completa(CSV_AVISTA.encode())
    previa = montar_previa(session, linhas, "Nubank", VENCIMENTO)
    previa[0]["categorias"] = "casa"
    gravar(session, "Nubank", VENCIMENTO, aceitar_com_categorias(previa), total_cents=8263)
    session.commit()
    cadastrar(session, "almeida", CONTEM, "mercado")

    gravar(session, "Nubank", VENCIMENTO, aceitar_com_categorias(montar_previa(session, linhas, "Nubank", VENCIMENTO)), total_cents=8263)
    session.commit()
    item = session.exec(select(FaturaItem).where(FaturaItem.nome_original == "Almeida Mercados")).first()
    assert item.categorias == "casa"


def test_regra_nao_preenche_pessoa(session):
    session.add(Tag(name="ana", kind="pessoa"))
    session.commit()
    with pytest.raises(ValueError):
        criar_regra(session, "almeida", CONTEM, "ana")


# --- Propagação de renomear e excluir categoria ------------------------------------


def test_renomear_categoria_troca_nome_nas_regras(session):
    session.add(Tag(name="mercado", kind="categoria"))
    session.commit()
    cadastrar(session, "almeida", CONTEM, "mercado, casa")
    renomear_em_regras(session, "mercado", "supermercado")
    session.commit()
    assert session.exec(select(RegraCategoria)).first().categorias == "supermercado, casa"


def test_renomear_pelo_router_atualiza_regra(session):
    session.add(Tag(name="mercado", kind="categoria"))
    session.commit()
    cadastrar(session, "almeida", CONTEM, "mercado")
    tag = session.exec(select(Tag).where(Tag.name == "mercado")).first()
    update_tag(tag.id, name="supermercado", tipo=None, session=session)
    assert session.exec(select(RegraCategoria)).first().categorias == "supermercado"


def test_excluir_categoria_tira_nome_e_apaga_regra_vazia(session):
    session.add(Tag(name="mercado", kind="categoria"))
    session.add(Tag(name="casa", kind="categoria"))
    session.commit()
    cadastrar(session, "almeida", CONTEM, "mercado")
    cadastrar(session, "loja", CONTEM, "mercado, casa")
    remover_de_regras(session, "mercado")
    session.commit()
    regras = session.exec(select(RegraCategoria)).all()
    assert [(r.padrao, r.categorias) for r in regras] == [("loja", "casa")]


def test_excluir_pelo_router_remove_da_regra(session):
    session.add(Tag(name="mercado", kind="categoria"))
    session.commit()
    cadastrar(session, "almeida", CONTEM, "mercado")
    tag = session.exec(select(Tag).where(Tag.name == "mercado")).first()
    delete_tag(tag.id, session=session)
    assert session.exec(select(RegraCategoria)).all() == []


def test_categoria_virou_pessoa_sai_das_regras(session):
    session.add(Tag(name="mercado", kind="categoria"))
    session.commit()
    cadastrar(session, "almeida", CONTEM, "mercado")
    tag = session.exec(select(Tag).where(Tag.name == "mercado")).first()
    update_tag(tag.id, name="mercado", tipo="pessoa", session=session)
    assert session.exec(select(RegraCategoria)).all() == []


# --- Rotas --------------------------------------------------------------------------


def test_rota_de_regras_vem_antes_da_rota_de_categoria():
    # O schema do OpenAPI sai de app.routes, na ordem de registro: é a mesma fonte do test_rotas
    caminhos = list(app.openapi()["paths"])
    assert "/categorias/regras" in caminhos, caminhos
    assert "/categorias/{tag_id}" in caminhos, caminhos
    assert caminhos.index("/categorias/regras") < caminhos.index("/categorias/{tag_id}"), caminhos


def test_criar_regra_pela_rota_redireciona_com_ok(session):
    resposta = criar_regra_route(padrao="almeida", operador=CONTEM, categorias="mercado", session=session)
    assert "ok=criada" in resposta.headers["location"]
    assert len(regras_ativas(session)) == 1


def test_criar_regra_invalida_pela_rota_redireciona_com_erro(session):
    resposta = criar_regra_route(padrao="a", operador=CONTEM, categorias="mercado", session=session)
    assert "erro=" in resposta.headers["location"]
    assert regras_ativas(session) == []


def test_editar_regra_pela_rota_nao_avisa_a_si_mesma(session):
    cadastrar(session, "almeida", CONTEM, "mercado")
    regra_salva = session.exec(select(RegraCategoria)).first()
    resposta = atualizar_regra_route(
        regra_salva.id, padrao="Almeida", operador=CONTEM, categorias="mercado, casa", session=session
    )
    assert "ok=salva" in resposta.headers["location"]
    assert "aviso=" not in resposta.headers["location"]
