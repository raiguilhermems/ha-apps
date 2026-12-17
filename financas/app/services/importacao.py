"""Prévia e gravação da importação da fatura do Nubank (arquivo OFX).

A prévia separa as linhas do arquivo em duas partes:
- Parcelados: cada compra vira um plano (do cartão, ou a receber se for de terceiro). A mesma
  compra pode aparecer mais de uma vez no arquivo, quando você adiantou parcelas: a menor parcela é a
  do mês da fatura, e as demais são adiantadas. Elas ficam pendentes até a fatura ser marcada
  como paga; aí são quitadas, e o desconto recebido fica registrado no plano.
- Compras de vencimento (à vista): entram na fatura como itens, para conferência. Se forem de
  terceiro, geram um reembolso no vencimento da fatura.

O total da fatura vem do saldo do arquivo (BALAMT), salvo se você digitar outro. A soma das compras
é só uma conferência: se não bater com o total, a prévia mostra um aviso, mas não impede a gravação.
"""

from datetime import date

from sqlalchemy import or_
from sqlmodel import Session, select

from app.models import (
    Account,
    DescontoAntecipacao,
    FaturaCartao,
    FaturaItem,
    ImportacaoIgnorada,
    InstallmentPlan,
    Tag,
    Transaction,
)
from app.services.cartoes import garantir_fatura, recalcular, tag_pessoa
from app.services.fatura_nubank import DescontoLinha, EstornoLinha, LinhaFatura, chave_nome, limpa_nome
from app.services.tags import parse_tags
from app.services.regras_categoria import categorias_para, regras_ativas
from app.services.parcelados import (
    converter_para_receber,
    criar_divisao,
    create_plan,
    generate_installments,
    garantir_parcela,
    renomear_plano,
    update_plan,
)

TOLERANCIA_CENTAVOS = 20

# "adiantada": parcela de compra já cadastrada. "nova_adiantada": parcela de compra que será criada agora.
ADIANTADAS = ("adiantada", "nova_adiantada")


def _cartao(session: Session, nome: str) -> Account | None:
    return session.exec(
        select(Account).where(Account.name == nome, Account.type == "cartao")
    ).first()


def _total_chave(linha: LinhaFatura) -> int:
    """Chave de total usada nas ignoradas: parcelas (>= 2) ou 0 para compras à vista."""
    return linha.total if linha.parcelado else 0


def _plano_existente(session: Session, linha: LinhaFatura, card_id: int) -> InstallmentPlan | None:
    # Parcelado normal guarda o cartão em account_id; compra de terceiro (receber) em cartao_origem_id
    planos = session.exec(
        select(InstallmentPlan).where(
            or_(
                InstallmentPlan.account_id == card_id,
                InstallmentPlan.cartao_origem_id == card_id,
            ),
            InstallmentPlan.installments_total == linha.total,
            InstallmentPlan.dividido_de_id.is_(None),
        )
    ).all()
    if linha.fitid:
        # O FITID identifica o plano no banco: é a forma segura de reconhecer a compra
        for p in planos:
            if p.origem_fitid and p.origem_fitid == linha.fitid:
                return p
    for p in planos:
        if p.origem_fitid and linha.fitid:
            continue  # plano de outra compra, mesmo que o nome seja igual
        if p.origem_csv:
            mesmo_nome = chave_nome(limpa_nome(p.origem_csv)) == chave_nome(linha.nome)
        else:
            mesmo_nome = chave_nome(p.description) == chave_nome(linha.nome)
        if mesmo_nome and abs(p.installment_cents - linha.valor_cents) <= TOLERANCIA_CENTAVOS:
            return p
    return None


def _ignorada(session: Session, linha: LinhaFatura, card_id: int) -> bool:
    registros = session.exec(
        select(ImportacaoIgnorada).where(
            ImportacaoIgnorada.total == _total_chave(linha),
            ImportacaoIgnorada.account_id == card_id,
        )
    ).all()
    for r in registros:
        if chave_nome(limpa_nome(r.nome_original)) != chave_nome(linha.nome):
            continue
        if abs(r.valor_cents - linha.valor_cents) > TOLERANCIA_CENTAVOS:
            continue
        # À vista: a mesma compra só conta na mesma data (uma compra igual em outro dia é outra)
        if not linha.parcelado and r.data_compra != linha.data:
            continue
        return True
    return False


def _itens_registrada(
    session: Session, linha: LinhaFatura, card_id: int, usados: set[int]
) -> list[FaturaItem]:
    """Itens à vista já lançados, para esta linha do arquivo: mesma data, título e valor.

    Cada item serve a uma linha só (usados), para compras iguais no mesmo dia não se misturarem.
    Com parte de terceiro são duas linhas (sua e de terceiro), que somam o valor da compra.
    """
    livres = [
        i
        for i in session.exec(
            select(FaturaItem)
            .join(FaturaCartao, FaturaItem.fatura_id == FaturaCartao.id)
            .where(
                FaturaCartao.account_id == card_id,
                FaturaItem.kind == "vencimento",
                FaturaItem.data_compra == linha.data,
                FaturaItem.nome_original == linha.nome_original,
            )
            .order_by(FaturaItem.id)
        ).all()
        if i.id not in usados
    ]
    for item in livres:
        if item.valor_cents == linha.valor_cents:
            usados.add(item.id)
            return [item]
    for sua in (i for i in livres if i.destino == "sua"):
        for terceiro in (i for i in livres if i.destino == "terceiro"):
            if sua.valor_cents + terceiro.valor_cents == linha.valor_cents:
                usados.update({sua.id, terceiro.id})
                return [sua, terceiro]
    return []


def _reais_txt(cents: int) -> str:
    return f"{cents / 100:.2f}".replace(".", ",")


def _prefill_registrada(itens: list[FaturaItem]) -> dict:
    """O que já estava lançado: nome exibido, categorias e a parte de terceiro."""
    sua = [i for i in itens if i.destino == "sua"]
    terceiros = [i for i in itens if i.destino == "terceiro"]
    nome = (sua[0] if sua else itens[0]).descricao
    categorias = next((i.categorias for i in itens if i.categorias), "")
    if not terceiros:
        return {"nome": nome, "terceiro": False, "pessoa": "", "categorias": categorias, "dividido_txt": ""}
    t = terceiros[0]
    # Com parte sua, a de terceiro é a parte fixa; sem parte sua, é a compra inteira
    dividido = _reais_txt(t.valor_cents) if sua else ""
    return {"nome": nome, "terceiro": True, "pessoa": t.pessoa, "categorias": categorias, "dividido_txt": dividido}


def _prefill_plano(session: Session, plano: InstallmentPlan) -> dict:
    """Terceiro, quem paga e categorias do parcelado, para a prévia já vir preenchida."""
    nomes = parse_tags(plano.tags_text)
    categorias = ", ".join(
        t.name
        for t in session.exec(select(Tag).where(Tag.name.in_(nomes), Tag.kind == "categoria")).all()
    ) if nomes else ""
    if plano.tipo == "receber":
        return {"terceiro": True, "pessoa": plano.pessoa, "categorias": categorias, "dividido_txt": ""}
    if plano.dividido_cents:
        twin = session.exec(select(InstallmentPlan).where(InstallmentPlan.dividido_de_id == plano.id)).first()
        return {
            "terceiro": True,
            "pessoa": twin.pessoa if twin else "",
            "categorias": categorias,
            "dividido_txt": _reais_txt(plano.dividido_cents),
        }
    return {"terceiro": False, "pessoa": "", "categorias": categorias, "dividido_txt": ""}


def sem_pessoa(itens: list[dict]) -> list[str]:
    """Nomes das compras marcadas como de outra pessoa, mas sem o nome de quem paga."""
    return [
        i["linha"].nome
        for i in itens
        if (i.get("terceiro") or _valor_dividido(i) > 0) and not _tem_nome(i.get("pessoa", ""))
    ]


def _tem_nome(texto: str) -> bool:
    """Tem algum nome de verdade? Vírgula ou ponto e vírgula sozinhos não contam."""
    return any(parte.strip() for parte in texto.replace(";", ",").split(","))


def _valor_dividido(item: dict) -> int:
    return int(item.get("dividido_cents") or 0)


def _categorias_da_linha(item: dict) -> str:
    """Categorias que a linha leva. Compra 100% de terceiro não leva categoria: só quem paga importa."""
    if item.get("terceiro") and not _valor_dividido(item):
        return ""
    return item.get("categorias", "")


def _dividido_do_grupo(itens: list[dict]) -> int:
    """Parte fixa por parcela que terceiro paga nesta compra. Zero se a compra não é dividida.

    Com "de outra pessoa" marcado e sem valor, a parcela inteira é dele (como antes). Com valor,
    é só essa parte. O valor vale para todas as linhas da compra.
    Levanta ValueError se algo estiver inconsistente; nada é gravado nesse caso.
    """
    nome = itens[0]["linha"].nome
    valores = {_valor_dividido(i) for i in itens if _valor_dividido(i) > 0}
    if not valores:
        return 0
    if len(valores) > 1:
        raise ValueError(f"{nome}: a parte de terceiro tem valores diferentes entre as parcelas. Use o mesmo valor")
    dividido = valores.pop()
    for i in itens:
        if dividido >= i["linha"].valor_cents:
            raise ValueError(f"{nome}: a parte de terceiro deve ser menor que a parcela de {_reais(i['linha'].valor_cents)}")
    return dividido


def total_do_arquivo(
    linhas: list[LinhaFatura],
    descontos: list[DescontoLinha] | tuple = (),
    estornos: list[EstornoLinha] | tuple = (),
) -> int:
    """Total da fatura pelas próprias linhas: compras, menos estornos e descontos de antecipação."""
    return (
        sum(l.valor_cents for l in linhas)
        - sum(d.valor_cents for d in descontos)
        - sum(e.valor_cents for e in estornos)
    )


def diferenca_total(
    linhas: list[LinhaFatura],
    total_cents: int,
    descontos: list[DescontoLinha] | tuple = (),
    estornos: list[EstornoLinha] | tuple = (),
) -> int:
    """Total informado menos a soma das linhas. Zero quando batem (ou diferem só em 1 centavo, arredondamento
    do banco). Só serve de aviso."""
    diferenca = total_cents - total_do_arquivo(linhas, descontos, estornos)
    return 0 if abs(diferenca) <= 1 else diferenca


def _e_estorno_da(r: dict, e: EstornoLinha) -> bool:
    """Estorno que pode ser desta compra: mesmo nome e, na compra à vista, mesmo valor.

    Parcelado não confere valor: o estorno pode ser de uma parcela ou da compra toda.
    """
    if chave_nome(e.nome) != chave_nome(r["nome"]):
        return False
    return r["linha"].parcelado or r["linha"].valor_cents == e.valor_cents


def marcar_possiveis_estornos(previa: list[dict], estornos: list[EstornoLinha] | tuple = ()) -> None:
    """Marca na prévia as compras que podem ter sido estornadas (alerta, não muda nada)."""
    for r in previa:
        r["possivel_estorno"] = any(_e_estorno_da(r, e) for e in estornos)


def estornos_previa(previa: list[dict], estornos: list[EstornoLinha] | tuple = ()) -> list[dict]:
    """Estornos do arquivo, para conhecimento. Diz se a compra estornada também está na prévia."""
    return [
        {
            "data": e.data,
            "nome_original": e.nome_original,
            "valor_cents": e.valor_cents,
            "compra_na_previa": any(_e_estorno_da(r, e) for r in previa),
        }
        for e in estornos
    ]


def _reais(cents: int) -> str:
    texto = f"{cents / 100:,.2f}"  # 1,234.56
    return "R$ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")


def _numero_no_mes(plano: InstallmentPlan, referencia: str) -> int:
    """Número da parcela do plano que cai no mês da fatura (AAAA-MM)."""
    ya, ma = map(int, plano.first_due_month.split("-"))
    yb, mb = map(int, referencia.split("-"))
    return (yb - ya) * 12 + (mb - ma) + 1


def _tx_parcela(session: Session, plan_id: int, n: int) -> Transaction | None:
    return session.exec(
        select(Transaction).where(
            Transaction.installment_plan_id == plan_id,
            Transaction.installment_n == n,
        )
    ).first()


def _agrupar(linhas: list[LinhaFatura]) -> list[list[int]]:
    """Agrupa as linhas parceladas por compra: mesmo FITID (ou, sem ele, mesmo nome), total e valor.

    Duas linhas com o mesmo número de parcela não são a mesma compra (são compras iguais), então
    ficam em grupos separados.
    """
    grupos: list[list[int]] = []
    for i, l in enumerate(linhas):
        if not l.parcelado:
            continue
        for g in grupos:
            a = linhas[g[0]]
            if a.fitid and l.fitid:
                mesma = a.fitid == l.fitid
            else:
                mesma = chave_nome(a.nome) == chave_nome(l.nome)
            if (
                mesma
                and a.total == l.total
                and abs(a.valor_cents - l.valor_cents) <= TOLERANCIA_CENTAVOS
                and all(linhas[j].parcela != l.parcela for j in g)
            ):
                g.append(i)
                break
        else:
            grupos.append([i])
    return grupos


def vincular_descontos(
    nomes: dict[str, str], descontos: list[DescontoLinha], fitids: dict[str, str] | None = None
) -> tuple[dict[str, int], list[str]]:
    """Liga cada desconto à compra. Devolve (desconto por grupo, avisos).

    Pelo FITID do desconto quando ele bate com uma compra do arquivo. Sem isso, liga pelo nome, e só
    quando há exatamente uma compra com esse nome. Caso contrário o desconto não é gravado, e a prévia
    avisa para conferir.
    """
    por_nome: dict[str, list[str]] = {}
    for grupo, nome in nomes.items():
        por_nome.setdefault(chave_nome(nome), []).append(grupo)
    por_fitid = {f: g for g, f in (fitids or {}).items() if f}

    atribuido: dict[str, int] = {}
    avisos: list[str] = []
    for d in descontos:
        if d.fitid and d.fitid in por_fitid:
            g = por_fitid[d.fitid]
            atribuido[g] = atribuido.get(g, 0) + d.valor_cents
            continue
        candidatos = por_nome.get(chave_nome(d.nome), [])
        if len(candidatos) == 1:
            atribuido[candidatos[0]] = atribuido.get(candidatos[0], 0) + d.valor_cents
        else:
            motivo = (
                "há mais de uma compra com este nome"
                if candidatos
                else "não há compra parcelada com este nome neste arquivo"
            )
            avisos.append(
                f"Desconto de {_reais(d.valor_cents)} em {d.nome} não foi vinculado ({motivo}). Confira."
            )
    return atribuido, avisos


def _linha_previa(
    linha: LinhaFatura,
    status: str,
    incluir: bool,
    plano_id: int | None,
    nome: str,
    grupo: str | None,
    desconto: int,
) -> dict:
    return {
        "linha": linha,
        "status": status,
        "plano_id": plano_id,
        "nome": nome,
        "incluir": incluir,
        "terceiro": False,
        "pessoa": "",
        "grupo": grupo,
        "desconto_cents": desconto,
        "mostra_desconto": False,
    }


REGRA_PREENCHE = ("nova", "nova_adiantada", "existente", "registrada")


def _com_regra(item: dict, regras: list) -> None:
    """Preenche as categorias da linha pelas regras, só se o campo estiver vazio.

    Vale para compras novas, parcelas de compras já cadastradas e compras à vista já lançadas.
    Nunca troca categoria que já estava preenchida. Adiantadas, pagas e ignoradas não entram.
    """
    if item["status"] not in REGRA_PREENCHE or item.get("categorias"):
        return
    texto = categorias_para(item["linha"].nome, regras)
    if texto:
        item["categorias"] = texto


def analisar_fatura(
    session: Session,
    linhas: list[LinhaFatura],
    cartao_nome: str,
    vencimento: date | None = None,
    descontos: list[DescontoLinha] | tuple = (),
) -> dict:
    """Prévia completa, na ordem do arquivo, e os avisos sobre os descontos.

    Sem vencimento, não há como saber o mês de cada parcela: os parcelados já cadastrados ficam
    como "existente" e nada é quitado (é o comportamento antigo).
    """
    card = _cartao(session, cartao_nome)
    card_id = card.id if card else None
    referencia = vencimento.strftime("%Y-%m") if vencimento else None
    previa: list[dict | None] = [None] * len(linhas)
    regras = regras_ativas(session)

    grupos = _agrupar(linhas)
    nomes = {f"g{k}": linhas[idxs[0]].nome for k, idxs in enumerate(grupos)}
    fitids = {f"g{k}": linhas[idxs[0]].fitid for k, idxs in enumerate(grupos)}
    desconto_do_grupo, avisos = vincular_descontos(nomes, list(descontos), fitids)

    for k, idxs in enumerate(grupos):
        grupo = f"g{k}"
        desconto = desconto_do_grupo.get(grupo, 0)
        rows = sorted(idxs, key=lambda i: linhas[i].parcela)
        plano = _plano_existente(session, linhas[rows[0]], card_id) if card_id else None

        if plano is not None:
            # Compra já cadastrada: a parcela do mês da fatura é a normal; as outras são adiantadas
            normal = _numero_no_mes(plano, referencia) if referencia else None
            na_faixa = normal is not None and 1 <= normal <= plano.installments_total
            for i in rows:
                linha = linhas[i]
                status, incluir = "existente", False
                if na_faixa and linha.parcela != normal:
                    tx = _tx_parcela(session, plano.id, linha.parcela)
                    if tx is not None and tx.status == "pago":
                        status = "paga"
                    else:
                        # Pendente até a fatura ser paga: se já está nesta fatura, não entra de novo
                        ja = _ja_na_fatura(session, card_id, referencia, plano.id, linha)
                        status, incluir = "adiantada", not ja
                previa[i] = _linha_previa(
                    linha, status, incluir, plano.id, plano.description, grupo, desconto
                )
                previa[i].update(_prefill_plano(session, plano))
                _com_regra(previa[i], regras)
        else:
            # Compra nova: um plano só. Sem desconto, a menor parcela é a do mês e as outras são
            # adiantadas. Com desconto no grupo, a compra é adiantada inteira (inclusive a menor).
            for pos, i in enumerate(rows):
                linha = linhas[i]
                if card_id and _ignorada(session, linha, card_id):
                    status, incluir = "ignorada", False
                elif pos == 0 and desconto == 0:
                    status, incluir = "nova", True
                else:
                    status, incluir = "nova_adiantada", True
                previa[i] = _linha_previa(linha, status, incluir, None, linha.nome, grupo, desconto)
                _com_regra(previa[i], regras)

        previa[rows[0]]["mostra_desconto"] = desconto > 0

    usados: set[int] = set()
    for i, linha in enumerate(linhas):
        if linha.parcelado:
            continue
        reg = _itens_registrada(session, linha, card_id, usados) if card_id else []
        if reg:
            previa[i] = _linha_previa(linha, "registrada", False, None, linha.nome, None, 0)
            previa[i].update(_prefill_registrada(reg))
            _com_regra(previa[i], regras)
            continue
        if card_id and _ignorada(session, linha, card_id):
            status, incluir = "ignorada", False
        else:
            status, incluir = "nova", True
        previa[i] = _linha_previa(linha, status, incluir, None, linha.nome, None, 0)
        _com_regra(previa[i], regras)

    return {"previa": previa, "avisos": avisos}


ORDEM_SITUACAO = ("nova", "existente", "paga", "registrada", "ignorada")


def _ordem_situacao(p: dict) -> tuple:
    """Situação primeiro (nova, cadastrada, paga, lançada, ignorada), depois a data."""
    ordem = ORDEM_SITUACAO.index(p["status"]) if p["status"] in ORDEM_SITUACAO else len(ORDEM_SITUACAO)
    return (ordem, str(p["linha"].data), p["linha"].nome_original or "")


def secoes_previa(previa: list[dict]) -> dict:
    """Separa a prévia em parcelas normais, adiantadas e à vista.

    Normais e à vista saem por situação e depois por data. As adiantadas saem agrupadas por
    compra, com as parcelas em ordem, para ver o desconto de cada compra junto das parcelas.
    """
    normais = sorted(
        (p for p in previa if p["linha"].parcelado and p["status"] not in ADIANTADAS), key=_ordem_situacao
    )
    avista = sorted((p for p in previa if not p["linha"].parcelado), key=_ordem_situacao)
    grupos: dict[str, dict] = {}
    for p in previa:
        if p["linha"].parcelado and p["status"] in ADIANTADAS:
            g = grupos.setdefault(
                p["grupo"],
                {"nome": p["nome"], "total": p["linha"].total, "desconto_cents": p["desconto_cents"], "linhas": []},
            )
            g["linhas"].append(p)
    for g in grupos.values():
        g["linhas"].sort(key=lambda p: p["linha"].parcela)
    adiantadas = sorted(grupos.values(), key=lambda g: chave_nome(g["nome"]))
    return {"normais": normais, "adiantadas": adiantadas, "avista": avista}


def montar_previa(
    session: Session,
    linhas: list[LinhaFatura],
    cartao_nome: str,
    vencimento: date | None = None,
    descontos: list[DescontoLinha] | tuple = (),
) -> list[dict]:
    return analisar_fatura(session, linhas, cartao_nome, vencimento, descontos)["previa"]


def _remover_ignorada(session: Session, linha: LinhaFatura, card_id: int) -> None:
    """Tira a compra da lista de ignoradas, quando ela é cadastrada depois."""
    registros = session.exec(
        select(ImportacaoIgnorada).where(
            ImportacaoIgnorada.total == _total_chave(linha),
            ImportacaoIgnorada.account_id == card_id,
        )
    ).all()
    for r in registros:
        if (
            chave_nome(limpa_nome(r.nome_original)) == chave_nome(linha.nome)
            and abs(r.valor_cents - linha.valor_cents) <= TOLERANCIA_CENTAVOS
            and (linha.parcelado or r.data_compra == linha.data)
        ):
            session.delete(r)


def _item_fatura(
    session: Session,
    fatura: FaturaCartao,
    linha: LinhaFatura,
    plano_id: int | None,
    terceiro: bool,
    pessoa: str,
    categorias: str,
    dividido: int = 0,
    nome: str = "",
) -> None:
    """Põe a compra na fatura. Com dividido, a parcela vira duas linhas: sua e de terceiro."""
    base = dict(
        fatura_id=fatura.id,
        kind="vencimento" if not linha.parcelado else "parcelado",
        descricao=(" ".join(nome.split()) or linha.nome),
        categorias=categorias,
        plan_id=plano_id,
        data_compra=linha.data,
        nome_original=linha.nome_original,
    )
    if dividido:
        session.add(FaturaItem(**base, valor_cents=linha.valor_cents - dividido, destino="sua", pessoa=""))
        session.add(
            FaturaItem(**base, valor_cents=dividido, destino="terceiro", pessoa=tag_pessoa(session, pessoa))
        )
        return
    session.add(
        FaturaItem(
            **base,
            valor_cents=linha.valor_cents,
            destino="terceiro" if terceiro else "sua",
            pessoa=tag_pessoa(session, pessoa) if terceiro else "",
        )
    )


def _ja_na_fatura(session: Session, card_id: int, referencia: str, plano_id: int, linha: LinhaFatura) -> bool:
    """A parcela desta compra já está na fatura do mês (lançada antes, ainda não paga)."""
    fatura = session.exec(
        select(FaturaCartao).where(FaturaCartao.account_id == card_id, FaturaCartao.referencia == referencia)
    ).first()
    if fatura is None:
        return False
    return (
        session.exec(
            select(FaturaItem.id).where(
                FaturaItem.fatura_id == fatura.id,
                FaturaItem.plan_id == plano_id,
                FaturaItem.nome_original == linha.nome_original,
                FaturaItem.data_compra == linha.data,
            )
        ).first()
        is not None
    )


def _ha_item_do_plano(session: Session, fatura: FaturaCartao, plano_id: int) -> bool:
    return (
        session.exec(
            select(FaturaItem.id).where(FaturaItem.fatura_id == fatura.id, FaturaItem.plan_id == plano_id)
        ).first()
        is not None
    )


def _dividir_itens_existentes(
    session: Session, fatura: FaturaCartao, plano_id: int, dividido: int, pessoa: str
) -> None:
    """Parcelas já na fatura deste mês ganham a parte de terceiro (a linha sua fica menor)."""
    itens = session.exec(
        select(FaturaItem).where(
            FaturaItem.fatura_id == fatura.id,
            FaturaItem.plan_id == plano_id,
            FaturaItem.destino == "sua",
        )
    ).all()
    for item in itens:
        session.add(
            FaturaItem(
                fatura_id=fatura.id,
                kind=item.kind,
                descricao=item.descricao,
                valor_cents=dividido,
                destino="terceiro",
                pessoa=tag_pessoa(session, pessoa),
                categorias=item.categorias,
                plan_id=plano_id,
                data_compra=item.data_compra,
                nome_original=item.nome_original,
            )
        )
        item.valor_cents -= dividido
        session.add(item)


def _registrar_desconto(session: Session, plan_id: int, referencia: str, valor_cents: int) -> None:
    registro = session.exec(
        select(DescontoAntecipacao).where(
            DescontoAntecipacao.plan_id == plan_id,
            DescontoAntecipacao.referencia == referencia,
        )
    ).first()
    if registro is None:
        session.add(DescontoAntecipacao(plan_id=plan_id, referencia=referencia, valor_cents=valor_cents))
    else:
        registro.valor_cents = valor_cents
        session.add(registro)


def _nome_editado(itens: list[dict]) -> str:
    """Primeiro nome que você mudou na prévia, em qualquer parcela da compra. Vazio se ficou o padrão."""
    for i in itens:
        nome = " ".join((i.get("nome") or "").split())
        linha = i.get("linha")
        padrao = linha.nome if linha is not None else ""
        if nome and nome != padrao:
            return nome
    return ""


def _criar_plano_da_compra(
    session: Session,
    card: Account,
    cartao_nome: str,
    referencia: str,
    dia: int,
    itens: list[dict],
) -> InstallmentPlan | None:
    """Cria o plano de uma compra nova, com a menor parcela como a do mês. None se nada foi marcado."""
    ativas = [i for i in itens if i["incluir"]]
    if not ativas:
        return None
    ancora = min(itens, key=lambda i: i["linha"].parcela)["linha"]
    terceiro = any(bool(i.get("terceiro")) for i in itens)
    pessoa = next((i.get("pessoa", "").strip() for i in itens if i.get("pessoa", "").strip()), "")
    nome = (_nome_editado(ativas) or ancora.nome).strip()
    categorias = "" if terceiro else ativas[0].get("categorias", "")

    if terceiro:
        plano = create_plan(
            session,
            nome,
            "a_receber",
            "",
            ancora.valor_cents,
            ancora.total,
            ancora.parcela,
            referencia,
            dia,
            categorias,
            tipo="receber",
            pessoa=pessoa,
            cartao_origem_id=card.id,
        )
    else:
        plano = create_plan(
            session,
            nome,
            "cartao",
            cartao_nome,
            ancora.valor_cents,
            ancora.total,
            ancora.parcela,
            referencia,
            dia,
            categorias,
        )
    plano.origem_csv = ancora.nome
    plano.origem_fitid = ancora.fitid
    session.add(plano)
    session.flush()
    return plano


def _gravar_compra(
    session: Session,
    card: Account,
    cartao_nome: str,
    referencia: str,
    dia: int,
    fatura: FaturaCartao | None,
    itens: list[dict],
    contagem: dict,
    dividido: int = 0,
) -> None:
    """Grava as linhas parceladas de uma compra. Uma compra gera um plano, mesmo com várias linhas."""
    plano = None
    for item in itens:
        if item.get("plano_id"):
            plano = session.get(InstallmentPlan, int(item["plano_id"]))
            break

    criado = False
    if plano is None:
        plano = _criar_plano_da_compra(session, card, cartao_nome, referencia, dia, itens)
        criado = plano is not None
        if criado and fatura is not None:
            # Parcelado criado por esta fatura: se a fatura for excluída, ele sai junto
            plano.fatura_origem_id = fatura.id
            session.add(plano)

    if plano is None:
        # Nada marcado: as linhas desmarcadas ficam como ignoradas, para não voltarem como novas
        for item in itens:
            linha = item["linha"]
            if not item["incluir"] and not _ignorada(session, linha, card.id):
                session.add(
                    ImportacaoIgnorada(
                        data_compra=linha.data,
                        nome_original=linha.nome,
                        total=_total_chave(linha),
                        account_id=card.id,
                        valor_cents=linha.valor_cents,
                    )
                )
                contagem["ignoradas"] += 1
        return

    # A marcação de terceiro vale para a compra inteira, mesmo nas linhas que não entram de novo
    # (uma compra já cadastrada, por exemplo, tem a linha "existente" marcada como terceiro)
    terceiro = any(bool(i.get("terceiro")) for i in itens)
    pessoa = next((i.get("pessoa", "") for i in itens if i.get("pessoa", "").strip()), "")
    categorias_grupo = "" if terceiro else next((i.get("categorias", "") for i in itens if i.get("categorias")), "")
    nome_grupo = _nome_editado(itens)

    # Compra já cadastrada marcada de terceiro: vira a receber (uma vez para a compra inteira)
    converteu = False
    if not criado and terceiro and plano.tipo == "pagar" and not plano.dividido_cents:
        # A parcela do mês (ou, se só houver adiantadas, a menor) define a inicial da cobrança
        ref = next((i["linha"] for i in itens if i["status"] == "existente"), None)
        if ref is None:
            ref = min((i["linha"] for i in itens), key=lambda l: l.parcela)
        converter_para_receber(session, plano, pessoa, card.id, ref.parcela, categorias_grupo, nome_grupo)
        converteu = True
        contagem["atualizadas"] += 1

    # A receber trazido por uma fatura começa no mês dela (ver generate_installments)
    if fatura is not None and plano.tipo == "receber" and not plano.desde_fatura:
        plano.desde_fatura = True
        session.add(plano)

    # Parte de terceiro fixa por parcela: cria o plano a receber da parte (uma vez por compra)
    eff_dividido = 0
    if not terceiro and plano.tipo == "pagar":
        if plano.dividido_cents and dividido and dividido != plano.dividido_cents:
            raise ValueError(
                f"{plano.description}: a parte de terceiro já é de "
                f"{_reais(plano.dividido_cents)} por parcela. Ajuste em Parcelados"
            )
        if not plano.dividido_cents and dividido:
            ref_div = next((i["linha"] for i in itens if i["status"] == "existente"), None)
            if ref_div is None:
                ref_div = min((i["linha"] for i in itens), key=lambda l: l.parcela)
            twin = criar_divisao(session, plano, dividido, pessoa, ref_div.parcela, categorias_grupo, nome_grupo)
            if fatura is not None:
                twin.desde_fatura = True
                session.add(twin)
            if not criado and nome_grupo:
                renomear_plano(session, plano, nome_grupo)
            if not criado and fatura is not None:
                _dividir_itens_existentes(session, fatura, plano.id, dividido, pessoa)
        eff_dividido = plano.dividido_cents

    for item in itens:
        linha = item["linha"]
        status = item["status"]
        categorias = "" if terceiro else item.get("categorias", "")

        if status in ("existente", "paga"):
            if status == "existente" and not converteu:
                nome_novo = " ".join((item.get("nome") or "").split())
                atuais = _prefill_plano(session, plano)["categorias"]
                # Compra de terceiro não mexe nas categorias que o plano já tem
                mudou_categorias = not terceiro and {c.strip() for c in categorias.split(",") if c.strip()} != {
                    c.strip() for c in atuais.split(",") if c.strip()
                }
                if (nome_novo and nome_novo != plano.description) or mudou_categorias:
                    dia_plano = plano.due_day if plano.tipo == "receber" else dia
                    update_plan(
                        session,
                        plano,
                        nome_novo or plano.description,
                        linha.valor_cents,
                        dia_plano,
                        atuais if terceiro else categorias,
                    )
                    contagem["atualizadas"] += 1
            if converteu and status == "existente" and fatura is not None:
                _item_fatura(session, fatura, linha, plano.id, True, pessoa, categorias, nome=item.get('nome', ''))
            elif (
                status == "existente"
                and eff_dividido
                and fatura is not None
                and not _ha_item_do_plano(session, fatura, plano.id)
            ):
                # Parcela deste mês já cadastrada, mas sem a parte de terceiro na fatura ainda
                _item_fatura(session, fatura, linha, plano.id, False, pessoa, categorias, eff_dividido, nome=item.get('nome', ''))
            continue

        if not item["incluir"]:
            continue
        if status == "ignorada":
            _remover_ignorada(session, linha, card.id)
        if status in ADIANTADAS and plano.tipo == "pagar" and not terceiro:
            # Adiantada fica pendente: só é marcada como paga quando a fatura for paga
            if garantir_parcela(session, plano, linha.parcela) is not None:
                contagem["adiantadas"] += 1
        if fatura is not None:
            _item_fatura(session, fatura, linha, plano.id, terceiro, pessoa, categorias, eff_dividido, nome=item.get('nome', ''))
        contagem["criadas"] += 1

    desconto = max((int(i.get("desconto_cents") or 0) for i in itens), default=0)
    if desconto > 0 and plano.tipo == "pagar":
        _registrar_desconto(session, plano.id, referencia, desconto)
        contagem["descontos"] += 1


def _preencher_categorias_lancadas(
    session: Session, linha: LinhaFatura, card_id: int, categorias: str, usados: set[int]
) -> None:
    """Compra à vista já lançada: grava a categoria nos itens dela, só onde estava vazia."""
    if not categorias.strip():
        return
    for item in _itens_registrada(session, linha, card_id, usados):
        if not item.categorias:
            item.categorias = categorias
            session.add(item)


def gravar(
    session: Session,
    cartao_nome: str,
    vencimento: date,
    itens: list[dict],
    total_cents: int | None = None,
) -> dict:
    """Grava as linhas marcadas e guarda as desmarcadas, para não reaparecerem como novas.

    - Parcelado: a compra vira um plano (cartão, ou a receber se for de terceiro). Parcelas
      adiantadas ficam pendentes até a fatura ser paga, e o desconto fica registrado no plano. Compra já
      cadastrada marcada de terceiro converte o parcelado de cartão em a receber.
    - Compra à vista: vira item da fatura (sua ou de terceiro).
    - Com total_cents, a fatura é criada ou atualizada com esse total, e a despesa dela no
      Início fica líquida do que é de terceiro. Sem total, só parcelados são gravados.
    """
    faltando = sem_pessoa(itens)
    if faltando:
        raise ValueError("Informe quem vai pagar para: " + ", ".join(faltando) + ". Nada foi gravado.")
    avulsas = [i for i in itens if i["incluir"] and not i["linha"].parcelado]
    if avulsas and total_cents is None:
        raise ValueError("Informe o total da fatura antes de gravar as compras à vista. Nada foi gravado.")

    card = _cartao(session, cartao_nome)
    if card is None:
        card = Account(name=cartao_nome, type="cartao")
        session.add(card)
        session.flush()

    referencia = vencimento.strftime("%Y-%m")
    dia = vencimento.day
    fatura = garantir_fatura(session, card, referencia, total_cents) if total_cents is not None else None
    contagem = {"criadas": 0, "atualizadas": 0, "ignoradas": 0, "adiantadas": 0, "descontos": 0}

    # Parcelados agrupados por compra (chave "grupo" da prévia; sem ela, cada linha é uma compra)
    compras: dict[str, list[dict]] = {}
    for pos, item in enumerate(itens):
        if item["linha"].parcelado:
            chave = str(item.get("grupo") or f"_{pos}")
            compras.setdefault(chave, []).append(item)
    divididos = {chave: _dividido_do_grupo(itens_compra) for chave, itens_compra in compras.items()}
    for chave, itens_compra in compras.items():
        if divididos[chave]:
            # Compra dividida: a marcação "de outra pessoa" vale só para a parte, não para a compra toda
            itens_compra = [{**i, "terceiro": False} for i in itens_compra]
        try:
            _gravar_compra(
                session, card, cartao_nome, referencia, dia, fatura, itens_compra, contagem, divididos[chave]
            )
        except ValueError as e:
            # Diz de qual compra é o erro, para dar para achar na prévia
            raise ValueError(f"{itens_compra[0]['linha'].nome}: {e}") from e

    usados_lancados: set[int] = set()
    for item in itens:
        linha: LinhaFatura = item["linha"]
        if linha.parcelado:
            continue
        if item["status"] == "registrada":
            # Já lançada: só preenche a categoria que estava vazia, sem mexer no resto
            _preencher_categorias_lancadas(session, linha, card.id, _categorias_da_linha(item), usados_lancados)
            continue
        terceiro = bool(item.get("terceiro"))
        categorias = _categorias_da_linha(item)
        if item["incluir"]:
            # Compra à vista de terceiro: com valor, só essa parte é dele; sem valor, a compra inteira
            dividido = _valor_dividido(item) if terceiro else 0
            if dividido >= linha.valor_cents:
                raise ValueError(
                    f"{linha.nome}: a parte de terceiro deve ser menor que a compra de {_reais(linha.valor_cents)}"
                )
            if item["status"] == "ignorada":
                _remover_ignorada(session, linha, card.id)
            if fatura is not None:
                try:
                    _item_fatura(
                        session, fatura, linha, None, terceiro, item.get("pessoa", ""), categorias, dividido
                    )
                except ValueError as e:
                    raise ValueError(f"{linha.nome}: {e}") from e
            contagem["criadas"] += 1
        elif not _ignorada(session, linha, card.id):
            session.add(
                ImportacaoIgnorada(
                    data_compra=linha.data,
                    nome_original=linha.nome,
                    total=_total_chave(linha),
                    account_id=card.id,
                    valor_cents=linha.valor_cents,
                )
            )
            contagem["ignoradas"] += 1

    if fatura is not None:
        recalcular(session, card, fatura)
    session.commit()
    generate_installments(session)
    session.commit()
    return contagem
