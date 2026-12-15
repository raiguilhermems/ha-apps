"""Cartões: cadastro, fatura mensal, compras da fatura e pagamento.

Modelo de reembolso:
- o total da fatura é digitado por você (não vem do CSV);
- cada compra da fatura é sua ou de terceiro (campo "destino");
- o que é de terceiro sai da sua despesa: a despesa da fatura no Início é o líquido
  (total menos terceiros). O líquido também fica guardado na fatura, para o histórico;
- cada pessoa que vai devolver vira um reembolso (a receber) no vencimento da fatura.
  Reembolso não conta como receita: a despesa já está líquida.

Ao marcar a despesa da fatura como paga (no Início ou aqui), quitam as parcelas e as
recorrências do cartão com vencimento no mês da fatura.
"""

import calendar
import re
import unicodedata
from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import (
    Account,
    FaturaCartao,
    FaturaItem,
    ImportacaoIgnorada,
    InstallmentPlan,
    RecurringRule,
    Tag,
    Transaction,
    TransactionTag,
)
from app.services.tags import CATEGORIA, PESSOA, parse_tags, reservar_categoria, set_tags
from app.services.util import add_months, mes_curto, month_bounds, nome_proprio

MES_RE = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
# Itens que geram um reembolso no vencimento. Parcelado de terceiro segue o cronograma do plano.
TIPOS_REEMBOLSO = ("vencimento", "manual")


def normaliza(nome: str) -> str:
    """Compara nomes sem diferença de maiúsculas, acento ou espaços."""
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.lower().split())


def listar(session: Session) -> list[Account]:
    return session.exec(
        select(Account).where(Account.type == "cartao").order_by(Account.name)
    ).all()


def buscar_por_nome(session: Session, nome: str) -> Account | None:
    alvo = normaliza(nome)
    for cartao in listar(session):
        if normaliza(cartao.name) == alvo:
            return cartao
    return None


def _valida(nome: str, dia: int | None, fechamento: int | None) -> str:
    """Nome e vencimento são obrigatórios. Fechamento é opcional aqui (a importação não o pede),
    mas, se vier, tem de ser um dia do mês. A tela de Cartões exige o fechamento."""
    nome = " ".join(nome.split())
    if not nome:
        raise ValueError("Informe o nome do cartão")
    if dia is None or not 1 <= dia <= 31:
        raise ValueError("Informe o dia de vencimento da fatura (de 1 a 31)")
    if fechamento is not None and not 1 <= fechamento <= 31:
        raise ValueError("O dia de fechamento da fatura deve estar entre 1 e 31")
    return nome


def validar_novo(session: Session, nome: str, dia: int | None, fechamento: int | None = None) -> str:
    """Valida um cartão que ainda não existe, sem gravar. Devolve o nome normalizado."""
    nome = _valida(nome, dia, fechamento)
    existente = buscar_por_nome(session, nome)
    if existente:
        raise ValueError(f"Já existe o cartão {existente.name}")
    return nome


def _nome_tag_cartao(nome: str) -> str:
    nomes = parse_tags(nome)
    return nomes[0] if nomes else nome.strip().lower()


def tag_do_cartao(session: Session, nome: str) -> Tag:
    """Categoria com o nome do cartão. Recebe a despesa de cada fatura, então o relatório mostra o cartão mês a mês."""
    return reservar_categoria(session, _nome_tag_cartao(nome), CATEGORIA, set(), "o cartão")


def nomes_exibidos_dos_cartoes(session: Session) -> dict[int, str]:
    """Id da categoria do cartão -> nome do cartão como foi cadastrado (com maiúsculas)."""
    tags = {t.name: t.id for t in session.exec(select(Tag)).all()}
    cartoes = session.exec(select(Account).where(Account.type == "cartao")).all()
    return {tags[_nome_tag_cartao(c.name)]: c.name for c in cartoes if _nome_tag_cartao(c.name) in tags}


def tags_dos_cartoes(session: Session) -> dict[int, int]:
    """Cartão (id) -> id da categoria com o nome dele, para os cartões que já têm categoria."""
    tags = {t.name: t.id for t in session.exec(select(Tag)).all()}
    cartoes = session.exec(select(Account).where(Account.type == "cartao")).all()
    return {c.id: tags[_nome_tag_cartao(c.name)] for c in cartoes if _nome_tag_cartao(c.name) in tags}


def _renomear_tag_do_cartao(session: Session, cartao: Account, nome_antigo: str) -> None:
    tag_nova = tag_do_cartao(session, cartao.name)
    tag_antiga = session.exec(select(Tag).where(Tag.name == _nome_tag_cartao(nome_antigo))).first()
    for fat in session.exec(select(FaturaCartao).where(FaturaCartao.account_id == cartao.id)).all():
        despesa = session.get(Transaction, fat.tx_despesa_id) if fat.tx_despesa_id else None
        if despesa is not None:
            set_tags(session, despesa, [tag_nova.name])
    if tag_antiga is not None and tag_antiga.id != tag_nova.id and tag_antiga.kind == CATEGORIA:
        if session.exec(select(TransactionTag).where(TransactionTag.tag_id == tag_antiga.id)).first() is None:
            session.delete(tag_antiga)


def criar(session: Session, nome: str, dia: int | None, fechamento: int | None = None) -> Account:
    nome = validar_novo(session, nome, dia, fechamento)
    cartao = Account(name=nome, type="cartao", dia_pagamento=dia, dia_fechamento=fechamento)
    session.add(cartao)
    session.flush()
    tag_do_cartao(session, cartao.name)
    return cartao


def atualizar(
    session: Session, cartao: Account, nome: str, dia: int | None, fechamento: int | None
) -> None:
    nome = _valida(nome, dia, fechamento)
    outro = buscar_por_nome(session, nome)
    if outro and outro.id != cartao.id:
        raise ValueError(f"Já existe o cartão {outro.name}")
    nome_antigo = cartao.name
    cartao.name = nome
    cartao.dia_pagamento = dia
    cartao.dia_fechamento = fechamento
    session.add(cartao)
    session.flush()
    _renomear_tag_do_cartao(session, cartao, nome_antigo)


def vinculos(session: Session, cartao: Account) -> int:
    planos = session.exec(
        select(InstallmentPlan).where(InstallmentPlan.account_id == cartao.id)
    ).all()
    recorrentes = session.exec(
        select(RecurringRule).where(RecurringRule.account_id == cartao.id)
    ).all()
    faturas = session.exec(
        select(FaturaCartao).where(FaturaCartao.account_id == cartao.id)
    ).all()
    return len(planos) + len(recorrentes) + len(faturas)


def excluir(session: Session, cartao: Account) -> None:
    if vinculos(session, cartao):
        raise ValueError(
            "Este cartão tem parcelamentos, recorrentes ou faturas vinculados e não pode ser excluído"
        )
    tag = session.exec(select(Tag).where(Tag.name == _nome_tag_cartao(cartao.name))).first()
    session.delete(cartao)
    if tag is not None and tag.kind == CATEGORIA:
        if session.exec(select(TransactionTag).where(TransactionTag.tag_id == tag.id)).first() is None:
            session.delete(tag)


def vencimento_fatura(ref: str, dia: int) -> date:
    """Dia de vencimento no mês ref (AAAA-MM). Se cair em fim de semana, vai para o próximo dia útil."""
    try:
        ano, mes = int(ref[:4]), int(ref[5:7])
    except ValueError:
        raise ValueError("Mês da fatura inválido")
    ultimo = calendar.monthrange(ano, mes)[1]
    d = date(ano, mes, min(dia, ultimo))
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def fechamento_fatura(ref: str, dia_fechamento: int, dia_vencimento: int) -> date:
    """Dia em que fecha a fatura que vence no mês ref.

    Se o fechamento cai depois do vencimento no calendário (ex.: fecha dia 25 e vence dia 5),
    a fatura fechou no mês anterior.
    """
    mes = ref if dia_fechamento < dia_vencimento else add_months(ref, -1)
    ano, m = int(mes[:4]), int(mes[5:7])
    return date(ano, m, min(dia_fechamento, calendar.monthrange(ano, m)[1]))


def buscar_fatura(session: Session, cartao_id: int, ref: str) -> FaturaCartao | None:
    return session.exec(
        select(FaturaCartao).where(
            FaturaCartao.account_id == cartao_id, FaturaCartao.referencia == ref
        )
    ).first()


def fatura_de_transacao(session: Session, tx: Transaction) -> FaturaCartao | None:
    """Fatura ligada a este lançamento do Início (despesa da fatura ou reembolso), se houver."""
    fatura = session.exec(
        select(FaturaCartao).where(FaturaCartao.tx_despesa_id == tx.id)
    ).first()
    if fatura is None and tx.fatura_id is not None:
        fatura = session.get(FaturaCartao, tx.fatura_id)
    if fatura is None:
        fatura = session.exec(
            select(FaturaCartao).where(FaturaCartao.tx_receita_id == tx.id)
        ).first()
    return fatura


def tag_pessoa(session: Session, nome: str) -> str:
    """Nome normalizado de quem vai pagar. Cria a categoria do tipo pessoa, se preciso."""
    nomes = parse_tags(" ".join(nome.replace(",", " ").replace(";", " ").split()))
    if not nomes:
        raise ValueError("Informe o nome de quem vai pagar")
    reservar_categoria(session, nomes[0], PESSOA, set(), "a pessoa")
    return nomes[0]


def _nome_unico(pessoa: str) -> str:
    nome = " ".join(pessoa.split())
    if "," in nome or ";" in nome:
        raise ValueError("Informe um nome só por vez")
    return nome


def _pendentes_do_cartao(session: Session, cartao_id: int, ref: str) -> list[Transaction]:
    """Parcelas e recorrências do cartão, ainda não pagas, com vencimento no mês ref."""
    start, end = month_bounds(ref)
    return list(
        session.exec(
            select(Transaction).where(
                Transaction.account_id == cartao_id,
                Transaction.kind == "despesa",
                Transaction.status == "pendente",
                Transaction.due_date >= start,
                Transaction.due_date < end,
            )
        ).all()
    )


def resumo_fatura(session: Session, cartao: Account, ref: str) -> dict:
    """Situação do cartão no mês ref: datas, fatura lançada, compras e reembolsos."""
    hoje = date.today()
    vence = None
    fecha = None
    if cartao.dia_pagamento:
        vence = vencimento_fatura(ref, cartao.dia_pagamento)
    if cartao.dia_pagamento and cartao.dia_fechamento:
        fecha = fechamento_fatura(ref, cartao.dia_fechamento, cartao.dia_pagamento)

    fatura = buscar_fatura(session, cartao.id, ref)
    despesa = session.get(Transaction, fatura.tx_despesa_id) if fatura else None
    previsto, pessoa_previsto = (0, "") if fatura is not None else terceiro_previsto(session, cartao, ref)
    itens = []
    reembolsos = []
    if fatura is not None:
        itens = session.exec(
            select(FaturaItem).where(FaturaItem.fatura_id == fatura.id).order_by(FaturaItem.id)
        ).all()
        reembolsos = session.exec(
            select(Transaction).where(Transaction.fatura_id == fatura.id).order_by(Transaction.id)
        ).all()
    pendentes = _pendentes_do_cartao(session, cartao.id, ref)

    if despesa is not None and despesa.status == "pago":
        situacao = "paga"
    elif fecha is None:
        situacao = "sem fechamento"
    elif hoje <= fecha:
        situacao = "em aberto"
    else:
        situacao = "fechada"

    return {
        "cartao": cartao,
        "vence": vence,
        "fecha": fecha,
        "fatura": fatura,
        "despesa": despesa,
        "itens": itens,
        "reembolsos": reembolsos,
        "situacao": situacao,
        "pendentes_qtd": len(pendentes) if despesa is not None and despesa.status == "pendente" else 0,
        "pendentes_valor": sum(t.amount_cents for t in pendentes)
        if despesa is not None and despesa.status == "pendente"
        else 0,
        "secoes": secoes_da_fatura(session, fatura, itens) if fatura is not None else {},
        "parcelas": {it.id: _texto_parcela(it) for it in itens},
        "terceiro_previsto": previsto,
        "pessoa_previsto": pessoa_previsto,
    }


_PARCELA_RE = re.compile(r"Parcela\s+(\d+)\s*/\s*(\d+)", re.IGNORECASE)


def _texto_parcela(item: FaturaItem) -> str:
    """Número da parcela como veio no CSV ("3/10"), ou vazio se a compra não é parcelada."""
    achado = _PARCELA_RE.search(item.nome_original or "")
    return f"{achado.group(1)}/{achado.group(2)}" if achado else ""


def _adiantada(session: Session, item: FaturaItem, referencia: str) -> bool:
    """Parcela de compra parcelada que não é a do mês da fatura (foi adiantada)."""
    if item.kind != "parcelado" or not item.plan_id:
        return False
    m = _PARCELA_RE.search(item.nome_original or "")
    plano = session.get(InstallmentPlan, item.plan_id)
    if m is None or plano is None:
        return False
    ya, ma = map(int, plano.first_due_month.split("-"))
    yb, mb = map(int, referencia.split("-"))
    do_mes = (yb - ya) * 12 + (mb - ma) + 1
    return int(m.group(1)) != do_mes


def secoes_da_fatura(session: Session, fatura: FaturaCartao, itens: list[FaturaItem]) -> dict[str, list[FaturaItem]]:
    """Itens da fatura por seção: vencimento, parcelada, adiantada e terceiro.

    Tudo que é de terceiro (à vista, parcelado ou lançado à mão) fica na seção Terceiro, que
    mostra quem paga. As outras seções são só das compras suas.
    """
    secoes: dict[str, list[FaturaItem]] = {"vencimento": [], "parcelada": [], "adiantada": [], "terceiro": []}
    for it in itens:
        if it.destino == "terceiro":
            secoes["terceiro"].append(it)
        elif it.kind in ("vencimento", "manual"):
            secoes["vencimento"].append(it)
        elif _adiantada(session, it, fatura.referencia):
            secoes["adiantada"].append(it)
        else:
            secoes["parcelada"].append(it)
    return secoes


def terceiro_previsto(session: Session, cartao: Account, ref: str) -> tuple[int, str]:
    """Parcelas a receber de terceiros que caem neste cartão no mês ref, e quem paga.

    Usado antes da fatura existir: sem fatura não há itens de terceiro para somar.
    """
    linhas = session.exec(
        select(Transaction, InstallmentPlan)
        .join(InstallmentPlan, Transaction.installment_plan_id == InstallmentPlan.id)
        .where(InstallmentPlan.tipo == "receber", InstallmentPlan.cartao_origem_id == cartao.id)
    ).all()
    total = 0
    pessoas: list[str] = []
    for tx, plano in linhas:
        if tx.due_date.strftime("%Y-%m") != ref:
            continue
        total += tx.amount_cents
        if plano.pessoa and plano.pessoa not in pessoas:
            pessoas.append(plano.pessoa)
    return total, ", ".join(pessoas)


def _apagar_tx(session: Session, tx: Transaction) -> None:
    for link in session.exec(
        select(TransactionTag).where(TransactionTag.transaction_id == tx.id)
    ).all():
        session.delete(link)
    session.delete(tx)


def _pessoa_da_tx(session: Session, tx: Transaction) -> str:
    tag = session.exec(
        select(Tag)
        .join(TransactionTag, TransactionTag.tag_id == Tag.id)
        .where(TransactionTag.transaction_id == tx.id, Tag.kind == "pessoa")
    ).first()
    return tag.name if tag else ""


def garantir_fatura(session: Session, cartao: Account, ref: str, total_cents: int) -> FaturaCartao:
    """Cria ou atualiza a fatura do mês ref com o total digitado, e a despesa dela no Início.

    Só exige o vencimento do cartão. Os valores (líquido, terceiros, reembolsos) são
    recalculados por recalcular().
    """
    if not MES_RE.fullmatch(ref or ""):
        raise ValueError("Mês da fatura inválido")
    if not cartao.dia_pagamento:
        raise ValueError("Complete o cadastro do cartão (vencimento) antes de lançar a fatura")
    if total_cents <= 0:
        raise ValueError("Informe o valor total da fatura")

    venc = vencimento_fatura(ref, cartao.dia_pagamento)
    descricao = f"Fatura {cartao.name} · {mes_curto(ref)}"
    fatura = buscar_fatura(session, cartao.id, ref)
    if fatura is None:
        despesa = Transaction(
            description=descricao, amount_cents=0, due_date=venc, kind="despesa", status="pendente"
        )
        session.add(despesa)
        session.flush()
        set_tags(session, despesa, [tag_do_cartao(session, cartao.name).name])
        fatura = FaturaCartao(
            account_id=cartao.id, referencia=ref, total_cents=total_cents, tx_despesa_id=despesa.id
        )
        session.add(fatura)
    despesa = session.get(Transaction, fatura.tx_despesa_id)
    despesa.description = descricao
    despesa.due_date = venc
    fatura.total_cents = total_cents
    session.add_all([despesa, fatura])
    session.flush()
    return fatura


def recalcular(session: Session, cartao: Account, fatura: FaturaCartao) -> None:
    """Atualiza a despesa (líquido), os totais e os reembolsos da fatura a partir dos itens.

    Levanta ValueError se a fatura não puder mudar (ex.: já paga). O chamador faz rollback.
    """
    itens = session.exec(select(FaturaItem).where(FaturaItem.fatura_id == fatura.id)).all()
    terceiro = sum(i.valor_cents for i in itens if i.destino == "terceiro")
    if terceiro > fatura.total_cents:
        raise ValueError(
            "O que é de terceiro passa do total da fatura. Confira o total ou as compras"
        )
    liquido = fatura.total_cents - terceiro

    despesa = session.get(Transaction, fatura.tx_despesa_id)
    if despesa.status == "pago" and despesa.amount_cents != liquido:
        raise ValueError("Desfaça o pagamento da fatura antes de mudar os valores dela")
    venc = vencimento_fatura(fatura.referencia, cartao.dia_pagamento)
    despesa.amount_cents = liquido
    despesa.due_date = venc
    session.add(despesa)
    set_tags(session, despesa, [tag_do_cartao(session, cartao.name).name])

    # Um reembolso por compra de terceiro (à vista e lançamentos manuais), no vencimento da fatura.
    # Cada um aparece no Início com o nome da compra, para saber o que é cada valor.
    desejados = [
        (
            i.pessoa,
            i.descricao
            if i.kind == "manual"  # já traz nome, mês e cartão
            else (
                f"{nome_proprio(i.pessoa)}"
                + (f" · {i.data_compra.strftime('%d/%m/%Y')}" if i.data_compra else "")
                + f" · {i.descricao}"
            ),
            i.valor_cents,
        )
        for i in itens
        if i.destino == "terceiro" and i.kind in TIPOS_REEMBOLSO and i.valor_cents > 0
    ]

    atuais = list(session.exec(select(Transaction).where(Transaction.fatura_id == fatura.id)).all())
    if fatura.tx_receita_id:
        legado = session.get(Transaction, fatura.tx_receita_id)
        if legado is not None and legado.id not in {t.id for t in atuais}:
            atuais.append(legado)

    if any(tx.status == "pago" for tx in atuais):
        # Com recebimento marcado, só dá para deixar como está: mudar os reembolsos exige desfazer antes
        if sorted((tx.description, tx.amount_cents) for tx in atuais) != sorted(
            (d, v) for _, d, v in desejados
        ):
            raise ValueError(
                "Já há um recebimento marcado nesta fatura. Desfaça-o no Início antes de mudar as compras de terceiro"
            )
    else:
        for tx in atuais:
            _apagar_tx(session, tx)
        session.flush()
        for pessoa, descricao, valor in desejados:
            tx = Transaction(
                description=descricao,
                amount_cents=valor,
                due_date=venc,
                kind="receita",
                reembolso=True,
                fatura_id=fatura.id,
                account_id=None,
            )
            session.add(tx)
            session.flush()
            set_tags(session, tx, [pessoa])

    fatura.terceiro_cents = terceiro
    fatura.liquido_cents = liquido
    fatura.pessoa = ", ".join(sorted({pessoa for pessoa, _, _ in desejados}))
    fatura.tx_receita_id = None
    session.add(fatura)
    session.flush()


def lancar_fatura(
    session: Session,
    cartao: Account,
    ref: str,
    total_cents: int,
    terceiro_cents: int,
    pessoa: str = "",
) -> FaturaCartao:
    """Lança o total da fatura e, se houver, um valor de terceiro digitado à mão.

    O valor à mão vira um item "manual" da fatura. Compras importadas continuam na fatura.
    Levanta ValueError, sem gravar nada, se algo estiver errado (o chamador faz rollback).
    """
    if not 0 <= terceiro_cents <= total_cents:
        raise ValueError("O valor pago por terceiro deve ficar entre zero e o total da fatura")
    nome = _nome_unico(pessoa) if terceiro_cents > 0 else ""
    if terceiro_cents > 0 and not nome:
        raise ValueError("Informe, em 'Quem pagou (à mão)', o nome de quem pagou por terceiro")

    fatura = garantir_fatura(session, cartao, ref, total_cents)
    for item in session.exec(
        select(FaturaItem).where(FaturaItem.fatura_id == fatura.id, FaturaItem.kind == "manual")
    ).all():
        session.delete(item)
    session.flush()
    if terceiro_cents > 0:
        session.add(
            FaturaItem(
                fatura_id=fatura.id,
                kind="manual",
                descricao=f"{nome_proprio(nome)} · fatura {mes_curto(ref)} · {cartao.name}",
                valor_cents=terceiro_cents,
                destino="terceiro",
                pessoa=tag_pessoa(session, nome),
            )
        )
    session.flush()
    recalcular(session, cartao, fatura)
    return fatura


def _item_da_fatura(session: Session, fatura: FaturaCartao, item_id: int) -> FaturaItem:
    item = session.get(FaturaItem, item_id)
    if item is None or item.fatura_id != fatura.id:
        raise ValueError("Compra não encontrada nesta fatura")
    return item


def editar_item(
    session: Session,
    cartao: Account,
    fatura: FaturaCartao,
    item_id: int,
    descricao: str,
    destino: str,
    pessoa: str,
    categorias: str,
    dividido: int = 0,
) -> None:
    """Muda o nome, quem paga e as categorias de uma compra da fatura. Recalcula a fatura.

    Parcelado com valor de terceiro (dividido): só a parte dele é de terceiro; o resto segue sua.

    Parcelado também: a mudança vai para o plano, que atualiza as parcelas pendentes.
    O valor da compra vem do CSV e não muda aqui.
    """
    item = _item_da_fatura(session, fatura, item_id)
    descricao = " ".join(descricao.split())
    if not descricao:
        raise ValueError("Informe o nome da compra")
    if destino not in ("sua", "terceiro"):
        raise ValueError("Destino inválido")
    nome_pessoa = _nome_unico(pessoa) if destino == "terceiro" else ""
    if item.kind == "parcelado":
        _editar_parcelado(session, cartao, item, descricao, destino, nome_pessoa, categorias, dividido)
    else:
        item.descricao = descricao
        item.destino = destino
        item.pessoa = tag_pessoa(session, nome_pessoa) if destino == "terceiro" else ""
        item.categorias = " ".join(categorias.split())
        session.add(item)
    session.flush()
    recalcular(session, cartao, fatura)


def _editar_parcelado(
    session: Session,
    cartao: Account,
    item: FaturaItem,
    descricao: str,
    destino: str,
    nome_pessoa: str,
    categorias: str,
    dividido: int = 0,
) -> None:
    """Parcelado editado na fatura: vai para o plano, e as parcelas pendentes acompanham."""
    # Import local: parcelados já importa este módulo
    from app.services.parcelados import converter_para_receber, update_plan

    plano = session.get(InstallmentPlan, item.plan_id) if item.plan_id else None
    if plano is None:
        raise ValueError("Parcelado não encontrado")
    categorias = " ".join(categorias.split())
    if plano.dividido_cents:
        # Compra com parte de terceiro: nome e categorias mudam aqui; quem paga e a parte, em Parcelados
        mudou_destino = destino != item.destino
        mudou_pessoa = destino == "terceiro" and nome_pessoa.strip().lower() != (item.pessoa or "").lower()
        if mudou_destino or mudou_pessoa:
            raise ValueError("Compra com parte de terceiro: quem paga e a parte mudam em Parcelados")
        if dividido and dividido != plano.dividido_cents:
            # Nova parte de terceiro: vale para o parcelado inteiro, como em Parcelados
            from app.services.parcelados import editar_divisao

            afetadas = editar_divisao(
                session, plano, descricao, plano.installment_cents, dividido, plano.due_day, categorias
            )
            for fid in sorted(afetadas - {item.fatura_id}):
                outra = session.get(FaturaCartao, fid)
                recalcular(session, session.get(Account, outra.account_id), outra)
        else:
            update_plan(session, plano, descricao, plano.installment_cents, plano.due_day, categorias)
            for twin in session.exec(select(InstallmentPlan).where(InstallmentPlan.dividido_de_id == plano.id)).all():
                update_plan(session, twin, descricao, twin.installment_cents, twin.due_day, categorias)
        item.descricao = descricao
        item.categorias = categorias
        session.add(item)
        return
    if destino == "terceiro" and dividido and plano.tipo == "pagar" and dividido < plano.installment_cents:
        # Só a parte dele: a parcela continua sendo sua, e a parte vira uma linha de terceiro
        from app.services.parcelados import criar_divisao

        m = _PARCELA_RE.search(item.nome_original or "")
        if m is None:
            raise ValueError("Não consegui achar o número da parcela desta compra")
        criar_divisao(session, plano, dividido, nome_pessoa, int(m.group(1)), categorias)
        update_plan(session, plano, descricao, plano.installment_cents, plano.due_day, categorias)
        item.valor_cents -= dividido
        item.descricao = descricao
        item.destino = "sua"
        item.pessoa = ""
        item.categorias = categorias
        session.add(item)
        session.add(
            FaturaItem(
                fatura_id=item.fatura_id,
                kind=item.kind,
                descricao=descricao,
                valor_cents=dividido,
                destino="terceiro",
                pessoa=tag_pessoa(session, nome_pessoa),
                categorias=categorias,
                plan_id=plano.id,
                data_compra=item.data_compra,
                nome_original=item.nome_original,
            )
        )
        return
    if destino == "terceiro":
        if not nome_pessoa:
            raise ValueError("Informe o nome de quem vai pagar")
        if plano.tipo == "pagar":
            # Vira a receber: as parcelas pendentes do cartão saem e as de terceiro entram
            converter_para_receber(session, plano, nome_pessoa, cartao.id, plano.parcela_inicial, categorias)
            plano.desde_fatura = True
        else:
            plano.pessoa = nome_pessoa
            session.add(plano)
    elif plano.tipo == "receber":
        raise ValueError(
            "Este parcelado é de terceiro. Para ele voltar a ser seu, exclua-o em Parcelados e cadastre de novo"
        )
    update_plan(session, plano, descricao, plano.installment_cents, plano.due_day, categorias)
    item.descricao = descricao
    item.destino = destino
    item.pessoa = tag_pessoa(session, nome_pessoa) if destino == "terceiro" else ""
    item.categorias = categorias
    session.add(item)


def excluir_item(session: Session, cartao: Account, fatura: FaturaCartao, item_id: int) -> None:
    """Tira uma compra da fatura (à vista ou à mão). Se for de terceiro, o reembolso dela sai.

    Compra à vista removida vai para o histórico de ignoradas, para não voltar como nova
    quando o mesmo CSV for importado de novo.
    """
    item = _item_da_fatura(session, fatura, item_id)
    if item.kind == "parcelado":
        # Parcelado sai inteiro, como em Parcelados: as outras parcelas e a parte de terceiro também
        plano = session.get(InstallmentPlan, item.plan_id) if item.plan_id else None
        if plano is None:
            raise ValueError("Parcelado não encontrado")
        apagar_parcelado(session, plano)
        return
    if item.kind == "vencimento" and item.data_compra is not None:
        ja_ignorada = session.exec(
            select(ImportacaoIgnorada).where(
                ImportacaoIgnorada.account_id == cartao.id,
                ImportacaoIgnorada.total == 0,
                ImportacaoIgnorada.data_compra == item.data_compra,
                ImportacaoIgnorada.nome_original == item.nome_original,
                ImportacaoIgnorada.valor_cents == item.valor_cents,
            )
        ).first()
        if ja_ignorada is None:
            session.add(
                ImportacaoIgnorada(
                    data_compra=item.data_compra,
                    nome_original=item.nome_original,
                    total=0,
                    account_id=cartao.id,
                    valor_cents=item.valor_cents,
                )
            )
    session.delete(item)
    session.flush()
    recalcular(session, cartao, fatura)


def apagar_parcelado(session: Session, plano: InstallmentPlan) -> None:
    """Apaga o parcelado (e a parte de terceiro dele) e tira as compras dele das faturas.

    As faturas afetadas são recalculadas. Se alguma já estiver paga, nada é apagado.
    """
    from app.services.parcelados import delete_plan

    ids = [plano.id] + [
        t.id for t in session.exec(select(InstallmentPlan).where(InstallmentPlan.dividido_de_id == plano.id)).all()
    ]
    itens = session.exec(select(FaturaItem).where(FaturaItem.plan_id.in_(ids))).all()
    faturas: dict[int, FaturaCartao] = {}
    for i in itens:
        if i.fatura_id not in faturas:
            faturas[i.fatura_id] = session.get(FaturaCartao, i.fatura_id)
    for fat in faturas.values():
        despesa = session.get(Transaction, fat.tx_despesa_id) if fat.tx_despesa_id else None
        if despesa is not None and despesa.status == "pago":
            raise ValueError("A fatura desta compra já está paga. Desfaça o pagamento em Cartões antes de excluir")
    for i in itens:
        session.delete(i)
    session.flush()
    delete_plan(session, plano)
    session.flush()
    for fat in faturas.values():
        recalcular(session, session.get(Account, fat.account_id), fat)


def renomear_pessoa_nas_faturas(session: Session, antigo: str, novo: str) -> None:
    """Troca o nome de uma pessoa nas compras das faturas e recalcula os reembolsos.

    Chamada depois que a categoria já foi renomeada: os reembolsos seguem a categoria, e o
    recálculo atualiza a descrição e o vínculo deles.
    """
    itens = session.exec(select(FaturaItem).where(FaturaItem.pessoa == antigo)).all()
    faturas_ids = set()
    for item in itens:
        item.pessoa = novo
        session.add(item)
        faturas_ids.add(item.fatura_id)
    session.flush()
    for fatura_id in faturas_ids:
        fatura = session.get(FaturaCartao, fatura_id)
        cartao = session.get(Account, fatura.account_id)
        recalcular(session, cartao, fatura)


def aplicar_edicoes(session: Session, cartao: Account, fatura: FaturaCartao, alteracoes: list[dict]) -> None:
    """Aplica de uma vez as mudanças da tela de edição. Se uma falhar, nada é gravado."""
    for a in alteracoes:
        # Parte de compra dividida já saiu junto com a outra (ou com o parcelado): nada a fazer
        if session.exec(select(FaturaItem.id).where(FaturaItem.id == a["id"])).first() is None:
            continue
        if a["remover"]:
            excluir_item(session, cartao, fatura, a["id"])
        else:
            editar_item(
                session,
                cartao,
                fatura,
                a["id"],
                a["descricao"],
                a["destino"],
                a["pessoa"],
                a["categorias"],
                a.get("dividido", 0),
            )


def excluir_fatura(session: Session, fatura: FaturaCartao) -> None:
    """Remove a fatura, as compras dela, os lançamentos do Início e os parcelados que ela criou.

    Parcelado criado pela importação desta fatura sai junto, se nenhuma parcela dele (nem da parte
    de terceiro) estiver paga e se nenhuma outra fatura usar a compra. Compra que já existia antes
    da fatura continua em Parcelados.
    """
    from app.services.parcelados import delete_plan

    despesa = session.get(Transaction, fatura.tx_despesa_id)
    reembolsos = list(session.exec(select(Transaction).where(Transaction.fatura_id == fatura.id)).all())
    legado = session.get(Transaction, fatura.tx_receita_id) if fatura.tx_receita_id else None
    if legado is not None and legado.id not in {t.id for t in reembolsos}:
        reembolsos.append(legado)
    if despesa is not None and despesa.status == "pago":
        raise ValueError("Desfaça o pagamento da fatura antes de excluí-la")
    if any(r.status == "pago" for r in reembolsos):
        raise ValueError("Desfaça o recebimento dos reembolsos desta fatura antes de excluí-la")

    planos = list(
        session.exec(select(InstallmentPlan).where(InstallmentPlan.fatura_origem_id == fatura.id)).all()
    )
    for plano in planos:
        grupo = [plano, *session.exec(select(InstallmentPlan).where(InstallmentPlan.dividido_de_id == plano.id)).all()]
        ids = [p.id for p in grupo]
        paga = session.exec(
            select(Transaction.id).where(Transaction.installment_plan_id.in_(ids), Transaction.status == "pago")
        ).first()
        if paga is not None:
            raise ValueError(
                f"{plano.description}: há parcelas já pagas. Desfaça o pagamento delas em Parcelados antes de excluir a fatura"
            )

    for item in session.exec(select(FaturaItem).where(FaturaItem.fatura_id == fatura.id)).all():
        session.delete(item)
    session.flush()
    for plano in planos:
        usada_em_outra = session.exec(select(FaturaItem.id).where(FaturaItem.plan_id == plano.id)).first()
        if usada_em_outra is not None:
            # Outra fatura usa a compra: ela fica, só deixa de ser "criada" por esta fatura
            plano.fatura_origem_id = None
            session.add(plano)
        else:
            delete_plan(session, plano)
    session.delete(fatura)
    session.flush()
    for tx in [despesa, *reembolsos]:
        if tx is not None:
            _apagar_tx(session, tx)


def pares_divididos(session: Session, fatura: FaturaCartao) -> dict[int, int]:
    """Compras divididas com terceiro: a linha sua e a de terceiro, que formam uma compra só.

    Duas linhas com o mesmo nome, data e plano, uma "sua" e uma "terceiro". Devolve id -> id da outra.
    """
    itens = session.exec(select(FaturaItem).where(FaturaItem.fatura_id == fatura.id)).all()
    grupos: dict[tuple, list] = {}
    for it in itens:
        grupos.setdefault((it.kind, it.plan_id, it.nome_original, it.data_compra), []).append(it)
    pares: dict[int, int] = {}
    for grupo in grupos.values():
        if len(grupo) == 2 and {i.destino for i in grupo} == {"sua", "terceiro"}:
            a, b = grupo
            pares[a.id], pares[b.id] = b.id, a.id
    return pares


def grupos_da_tela(session: Session, fatura: FaturaCartao, linhas: list) -> dict[str, list]:
    """Compras da tela de edição, agrupadas como na prévia: parcelados, adiantadas e à vista.

    Dentro de cada grupo, as partes de uma compra dividida ficam juntas.
    """
    grupos: dict[str, list] = {"parcelados": [], "adiantadas": [], "avista": []}
    ordenadas = sorted(linhas, key=lambda l: (str(l.data_compra), l.nome_original or "", l.id))
    for it in ordenadas:
        if it.kind != "parcelado":
            grupos["avista"].append(it)
        elif _adiantada(session, it, fatura.referencia):
            grupos["adiantadas"].append(it)
        else:
            grupos["parcelados"].append(it)
    return grupos


def quitar_mes_do_cartao(session: Session, cartao_id: int, ref: str) -> int:
    """Marca como pagas as parcelas e recorrências do cartão do mês ref. Devolve quantas foram."""
    hoje = date.today()
    txs = _pendentes_do_cartao(session, cartao_id, ref)
    for t in txs:
        t.status = "pago"
        t.paid_date = hoje
        session.add(t)
    session.flush()
    return len(txs)


def quitar_adiantadas_da_fatura(session: Session, fatura: FaturaCartao) -> int:
    """Marca como pagas as parcelas adiantadas desta fatura (quando a fatura é paga)."""
    from app.services.parcelados import garantir_parcela

    hoje = date.today()
    quitadas = 0
    for item in session.exec(select(FaturaItem).where(FaturaItem.fatura_id == fatura.id)).all():
        if not _adiantada(session, item, fatura.referencia):
            continue
        plano = session.get(InstallmentPlan, item.plan_id)
        if plano.tipo != "pagar":
            continue
        n = int(_PARCELA_RE.search(item.nome_original or "").group(1))
        tx = garantir_parcela(session, plano, n)
        if tx is not None and tx.status != "pago":
            tx.status = "pago"
            tx.paid_date = hoje
            session.add(tx)
            quitadas += 1
    session.flush()
    return quitadas


def alternar_pagamento(session: Session, tx: Transaction) -> None:
    """Marca ou desmarca o lançamento como pago.

    Ao pagar a despesa de uma fatura, quita também as parcelas e recorrências do cartão no mês.
    Desfazer a fatura não reverte essas parcelas: elas podem ter sido pagas antes, de propósito.
    """
    if tx.status == "pendente":
        tx.status = "pago"
        tx.paid_date = date.today()
        session.add(tx)
        fatura = fatura_de_transacao(session, tx)
        if fatura is not None and tx.id == fatura.tx_despesa_id:
            quitar_mes_do_cartao(session, fatura.account_id, fatura.referencia)
            quitar_adiantadas_da_fatura(session, fatura)
    else:
        tx.status = "pendente"
        tx.paid_date = None
        session.add(tx)
