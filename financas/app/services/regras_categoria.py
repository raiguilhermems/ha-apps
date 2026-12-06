"""Regras de categoria: preenchem as categorias das compras novas na prévia da importação.

- A comparação usa o nome limpo da compra (sem "Parcela x/y") e ignora maiúsculas, acentos e
  espaços extras, como a comparação de nomes de cartão.
- Todas as regras ativas que casarem somam suas categorias, sem repetir nomes.
- Regras só preenchem categorias. Pessoas, recorrentes e cartões não são alvo de regra.
- Quem chama decide quando aplicar: a prévia só usa a regra em linhas novas com o campo vazio.
"""

from sqlmodel import Session, select

from app.models import Account, RegraCategoria, Tag
from app.services.cartoes import _nome_tag_cartao, normaliza
from app.services.tags import CATEGORIA, PESSOA, RECORRENTE, parse_tags, reservar_categoria

CONTEM = "contem"
COMECA = "comeca"
TERMINA = "termina"
OPERADORES = {CONTEM: "contém", COMECA: "começa com", TERMINA: "termina com"}
MINIMO_PADRAO = 2


def validar_padrao(padrao: str, operador: str) -> str:
    """Devolve o padrão com espaços arrumados. Recusa padrão curto demais, que casaria com quase tudo."""
    padrao = " ".join(padrao.split())
    if len(normaliza(padrao)) < MINIMO_PADRAO:
        raise ValueError(f"O padrão precisa ter pelo menos {MINIMO_PADRAO} letras.")
    if operador not in OPERADORES:
        raise ValueError("Operador inválido.")
    return padrao


def nomes_cartoes(session: Session) -> set[str]:
    return {_nome_tag_cartao(c.name) for c in session.exec(select(Account).where(Account.type == "cartao")).all()}


def validar_categorias(session: Session, texto: str) -> list[str]:
    """Confere as categorias da regra e cria as que não existem, como categoria comum.

    Só checa tudo antes de criar qualquer uma, para não deixar categoria criada por uma regra recusada.
    """
    nomes = parse_tags(texto)
    if not nomes:
        raise ValueError("Informe pelo menos uma categoria.")
    cartoes = nomes_cartoes(session)
    for nome in nomes:
        if nome in cartoes:
            raise ValueError(f"'{nome}' é um cartão. Cartões não podem ser usados em regras.")
        existente = session.exec(select(Tag).where(Tag.name == nome)).first()
        if existente is None or existente.kind == CATEGORIA:
            continue
        if existente.kind == PESSOA:
            raise ValueError(f"'{nome}' é uma pessoa. Regras só preenchem categorias.")
        if existente.kind == RECORRENTE:
            raise ValueError(f"'{nome}' é uma categoria de recorrência. Regras só usam categorias comuns.")
    for nome in nomes:
        reservar_categoria(session, nome, CATEGORIA, set(), "uma regra de categoria")
    return nomes


def _aviso_repetida(session: Session, padrao: str, operador: str, exceto_id: int | None) -> str | None:
    """Aviso (não bloqueia) quando já existe regra com o mesmo padrão e operador."""
    alvo = normaliza(padrao)
    for r in session.exec(select(RegraCategoria).where(RegraCategoria.operador == operador)).all():
        if r.id != exceto_id and normaliza(r.padrao) == alvo:
            return (
                f"Já existe uma regra com este padrão e operador ({r.padrao}: {r.categorias}). "
                "As categorias das regras que casarem são somadas."
            )
    return None


def criar_regra(session: Session, padrao: str, operador: str, categorias: str) -> str | None:
    """Cadastra a regra (sem commit). Devolve o aviso de padrão repetido, se houver."""
    padrao = validar_padrao(padrao, operador)
    nomes = validar_categorias(session, categorias)
    aviso = _aviso_repetida(session, padrao, operador, None)
    session.add(RegraCategoria(padrao=padrao, operador=operador, categorias=", ".join(nomes), ativa=True))
    return aviso


def atualizar_regra(
    session: Session, regra: RegraCategoria, padrao: str, operador: str, categorias: str
) -> str | None:
    """Edita a regra (sem commit). Devolve o aviso de padrão repetido, se houver."""
    padrao = validar_padrao(padrao, operador)
    nomes = validar_categorias(session, categorias)
    aviso = _aviso_repetida(session, padrao, operador, regra.id)
    regra.padrao = padrao
    regra.operador = operador
    regra.categorias = ", ".join(nomes)
    session.add(regra)
    return aviso


def regras_ativas(session: Session) -> list[RegraCategoria]:
    return list(
        session.exec(
            select(RegraCategoria).where(RegraCategoria.ativa == True).order_by(RegraCategoria.id)  # noqa: E712
        ).all()
    )


def _casa(nome_normalizado: str, padrao_normalizado: str, operador: str) -> bool:
    if operador == COMECA:
        return nome_normalizado.startswith(padrao_normalizado)
    if operador == TERMINA:
        return nome_normalizado.endswith(padrao_normalizado)
    return padrao_normalizado in nome_normalizado


def regras_que_casam(nome: str, regras: list[RegraCategoria]) -> list[RegraCategoria]:
    """Regras ativas cujo padrão casa com o nome. Pausadas nunca entram."""
    alvo = normaliza(nome)
    return [r for r in regras if r.ativa and _casa(alvo, normaliza(r.padrao), r.operador)]


def categorias_das_regras(casadas: list[RegraCategoria]) -> str:
    """Soma as categorias das regras, na ordem de cadastro, sem repetir nomes."""
    nomes: list[str] = []
    for r in casadas:
        for nome in parse_tags(r.categorias):
            if nome not in nomes:
                nomes.append(nome)
    return ", ".join(nomes)


def categorias_para(nome: str, regras: list[RegraCategoria]) -> str:
    return categorias_das_regras(regras_que_casam(nome, regras))


def resultado_do_nome(nome: str, regras: list[RegraCategoria]) -> dict:
    """Para a tela de teste: quais regras casam com o nome e o resultado somado."""
    casadas = regras_que_casam(nome, regras)
    return {"regras": casadas, "categorias": categorias_das_regras(casadas)}


def renomear_em_regras(session: Session, antigo: str, novo: str) -> None:
    """Quando uma categoria é renomeada, a regra passa a usar o novo nome. Sem commit."""
    for r in session.exec(select(RegraCategoria)).all():
        nomes = parse_tags(r.categorias)
        if antigo not in nomes:
            continue
        r.categorias = ", ".join(dict.fromkeys(novo if n == antigo else n for n in nomes))
        session.add(r)


def remover_de_regras(session: Session, nome: str) -> None:
    """Quando uma categoria sai (excluída ou virou pessoa), tira o nome das regras.

    Regra que fica sem categoria nenhuma é excluída. Sem commit.
    """
    for r in session.exec(select(RegraCategoria)).all():
        nomes = parse_tags(r.categorias)
        if nome not in nomes:
            continue
        restantes = [n for n in nomes if n != nome]
        if restantes:
            r.categorias = ", ".join(restantes)
            session.add(r)
        else:
            session.delete(r)
