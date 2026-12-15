"""Parcelados: cadastro, lançamento automático e cronograma.

Dois tipos de plano:
- pagar: compra parcelada que sai do seu dinheiro (cartão, boleto etc.). Vira despesa.
- receber: compra no cartão feita para outra pessoa, que vai devolver o valor. Vira receita,
  sem conta de cartão, para não entrar na fatura nem nas despesas.
"""

from datetime import date

from sqlmodel import Session, select

from app.models import Account, DescontoAntecipacao, InstallmentPlan, Tag, Transaction, TransactionTag
from app.services.cartoes import fechamento_fatura, renomear_pessoa_nas_faturas
from app.services.recurring import get_or_create_card
from app.services.tags import PESSOA, parse_tags, reservar_categoria, set_tags
from app.services.util import add_months, current_month, due_in_month
from app.services.settings import get_taxa_desconto
from app.services.util import nome_proprio


FORMAS = {
    "cartao": "Cartão",
    "boleto": "Boleto",
    "carne": "Carnê",
    "financiamento": "Financiamento",
    "outro": "Outro",
    "a_receber": "A receber",
}


def _months_between(a: str, b: str) -> int:
    ya, ma = map(int, a.split("-"))
    yb, mb = map(int, b.split("-"))
    return (yb - ya) * 12 + (mb - ma)


def _nome_pessoa(pessoa: str) -> str | None:
    """Nome normalizado da pessoa, usado como categoria do tipo pessoa."""
    texto = " ".join(pessoa.replace(",", " ").replace(";", " ").split())
    nomes = parse_tags(texto)
    return nomes[0] if nomes else None


def ids_da_pessoa(session: Session, nome: str) -> set[int]:
    """Lançamentos das compras a receber desta pessoa (são os únicos que podem ter a categoria dela)."""
    planos = [
        p.id
        for p in session.exec(select(InstallmentPlan).where(InstallmentPlan.tipo == "receber")).all()
        if _nome_pessoa(p.pessoa) == nome
    ]
    if not planos:
        return set()
    return set(
        session.exec(
            select(Transaction.id).where(Transaction.installment_plan_id.in_(planos))
        ).all()
    )


def _garantir_pessoa(session: Session, nome: str) -> None:
    """Cria a categoria como pessoa, ou promove uma categoria comum que só é usada por ela."""
    reservar_categoria(session, nome, PESSOA, ids_da_pessoa(session, nome), "a pessoa")


def renomear_pessoa(session: Session, tag: Tag, nome_novo: str) -> None:
    """Renomeia a pessoa: a categoria e os planos a receber dela acompanham o novo nome."""
    antigo = tag.name
    novo = _nome_pessoa(nome_novo)
    if not novo:
        raise ValueError("Informe o nome da pessoa")
    tag.name = novo
    session.add(tag)
    session.flush()
    planos = [
        p
        for p in session.exec(select(InstallmentPlan).where(InstallmentPlan.tipo == "receber")).all()
        if _nome_pessoa(p.pessoa) == antigo
    ]
    for plan in planos:
        plan.pessoa = " ".join(nome_novo.replace(",", " ").replace(";", " ").split())
        # Tira o nome antigo das categorias do plano; update_plan põe o novo no lugar
        categorias = ", ".join(n for n in parse_tags(plan.tags_text) if n != antigo)
        update_plan(session, plan, plan.description, plan.installment_cents, plan.due_day, categorias)
    renomear_pessoa_nas_faturas(session, antigo, novo)


def _tags_do_plano(tipo: str, pessoa: str, categorias: str) -> list[str]:
    """Categorias do plano. Em "receber", o nome da pessoa vira categoria automaticamente."""
    nomes = parse_tags(categorias)
    nome = _nome_pessoa(pessoa) if tipo == "receber" else None
    if nome and nome not in nomes:
        nomes.append(nome)
    return nomes


def _descricao(plan: InstallmentPlan, n: int) -> str:
    """Nome da parcela. A receber segue "Pessoa · data · descrição (n/total)"."""
    texto = f"{plan.description} ({n}/{plan.installments_total})"
    if plan.tipo == "receber" and plan.pessoa:
        vencimento = due_in_month(add_months(plan.first_due_month, n - 1), plan.due_day)
        return f"{nome_proprio(plan.pessoa)} · {vencimento.strftime('%d/%m/%Y')} · {texto}"
    return texto


def create_plan(
    session: Session,
    description: str,
    payment_method: str,
    card_name: str,
    installment_cents: int,
    total: int,
    current_n: int,
    current_ref: str,
    due_day: int,
    categorias: str = "",
    tipo: str = "pagar",
    pessoa: str = "",
    cartao_origem_id: int | None = None,
) -> InstallmentPlan:
    account_id = None
    if payment_method == "cartao":
        account_id = get_or_create_card(session, card_name).id
    plan = InstallmentPlan(
        description=description.strip(),
        payment_method=payment_method,
        account_id=account_id,
        installment_cents=installment_cents,
        installments_total=total,
        first_due_month=add_months(current_ref, -(current_n - 1)),
        due_day=due_day,
        tags_text=", ".join(_tags_do_plano(tipo, pessoa, categorias)),
        tipo=tipo,
        pessoa=pessoa.strip(),
        parcela_inicial=current_n,
        cartao_origem_id=cartao_origem_id,
    )
    session.add(plan)
    session.flush()
    if tipo == "receber":
        nome = _nome_pessoa(pessoa)
        if nome:
            _garantir_pessoa(session, nome)
    return plan


def generate_installments(session: Session, months_ahead: int = 12) -> int:
    """Cria as parcelas das próximas semanas/meses que ainda não existem."""
    base = current_month()
    target_end = add_months(base, months_ahead - 1)
    created = 0

    for plan in session.exec(select(InstallmentPlan)).all():
        receber = plan.tipo == "receber"
        if receber and plan.desde_fatura:
            # A receber vindo de fatura começa na parcela da fatura, mesmo se o mês já passou
            m = add_months(plan.first_due_month, max(plan.parcela_inicial, 1) - 1)
        else:
            m = base
            if plan.generated_until:
                m = max(base, add_months(plan.generated_until, 1))
        while m <= target_end:
            n = _months_between(plan.first_due_month, m) + 1
            # Em "receber", parcelas antes da atual não são criadas
            if 1 <= n <= plan.installments_total and not (receber and n < plan.parcela_inicial):
                exists = session.exec(
                    select(Transaction.id).where(
                        Transaction.installment_plan_id == plan.id,
                        Transaction.installment_n == n,
                    )
                ).first()
                if not exists:
                    tx = Transaction(
                        description=_descricao(plan, n),
                        amount_cents=plan.installment_cents,
                        due_date=due_in_month(m, plan.due_day),
                        kind="receita" if receber else "despesa",
                        reembolso=receber,
                        account_id=plan.account_id,
                        installment_plan_id=plan.id,
                        installment_n=n,
                        status="pendente",
                    )
                    session.add(tx)
                    session.flush()
                    set_tags(session, tx, parse_tags(plan.tags_text))
                    created += 1
            m = add_months(m, 1)
        plan.generated_until = target_end
        session.add(plan)

    session.commit()
    return created


def mes_da_fatura_aberta(session: Session, plan: InstallmentPlan, rows: list[dict], hoje: date) -> str | None:
    """Mês da parcela que cai na fatura do cartão que ainda está em aberto (fechamento não passou).

    Só vale para compras no cartão com vencimento e fechamento cadastrados. Essa parcela é
    paga pela fatura atual, então não é antecipável.
    """
    if not plan.account_id:
        return None
    cartao = session.get(Account, plan.account_id)
    if cartao is None or not cartao.dia_pagamento or not cartao.dia_fechamento:
        return None
    abertas = []
    for r in rows:
        if r["status"] != "pendente":
            continue
        fecha = fechamento_fatura(r["mes"], cartao.dia_fechamento, cartao.dia_pagamento)
        if fecha >= hoje:
            abertas.append((fecha, r["mes"]))
    return min(abertas)[1] if abertas else None


def schedule_summaries(session: Session) -> dict:
    base = current_month()
    today = date.today()
    plans_out = []
    saldo_pagar = 0
    saldo_receber = 0
    tags_map = {c.name: c.id for c in session.exec(select(Tag)).all()}
    kinds_map = {c.name: c.kind for c in session.exec(select(Tag)).all()}
    taxa = get_taxa_desconto(session)

    for p in session.exec(select(InstallmentPlan)).all():
        receber = p.tipo == "receber"
        txs = session.exec(
            select(Transaction).where(Transaction.installment_plan_id == p.id)
        ).all()
        by_n = {t.installment_n: t for t in txs}

        # Em "receber", as parcelas antes da inicial contam como já recebidas
        inicio = p.parcela_inicial if receber else 1
        # Parte de terceiro por parcela (só em plano seu dividido). A parcela cheia é o que o banco cobra.
        de_terceiro = 0 if receber else p.dividido_cents
        parte_sua = p.installment_cents - de_terceiro
        rows = []
        pagas = inicio - 1
        saldo = 0
        for n in range(inicio, p.installments_total + 1):
            m = add_months(p.first_due_month, n - 1)
            vencimento = due_in_month(m, p.due_day)
            t = by_n.get(n)
            tx_id = None
            if t is not None:
                tx_id = t.id
                if t.status == "pago":
                    status = "pago"
                elif vencimento < today:
                    status = "atrasada"
                else:
                    status = "pendente"
            elif m < base:
                status = "passada"
            else:
                status = "pendente"

            if status in ("pago", "passada"):
                pagas += 1
            else:
                # Saldo e somatório só contam a sua parte; a parcela cheia continua na linha
                saldo += parte_sua

            rows.append({
                "n": n,
                "mes": m,
                "vencimento": vencimento,
                "valor": parte_sua,
                "valor_total": p.installment_cents,
                "status": status,
                "tx_id": tx_id,
            })

        # Desconto estimado só para parcelas futuras (meses após o atual) ainda não pagas.
        # A parcela do mês corrente está aberta e não pode ser antecipada.
        desconto = 0
        if not receber and p.account_id:  # desconto só existe em compra no cartão
            # A parcela que já está na fatura aberta do cartão não tem desconto
            aberta = mes_da_fatura_aberta(session, p, rows, today)
            desconto = desconto_antecipacao(
                [(r["vencimento"], r["valor_total"]) for r in rows
                 if r["status"] == "pendente" and r["mes"] > base and r["mes"] != aberta],
                today,
                taxa,
            )

        # Desconto que o banco já deu por quitar antes (vem do CSV da fatura)
        recebido = sum(
            d.valor_cents
            for d in session.exec(
                select(DescontoAntecipacao).where(DescontoAntecipacao.plan_id == p.id)
            ).all()
        )

        restantes = p.installments_total - pagas
        concluido = restantes == 0
        if not concluido:
            if receber:
                saldo_receber += saldo
            else:
                saldo_pagar += saldo

        cartao_nome = ""
        if p.account_id:
            acc = session.get(Account, p.account_id)
            cartao_nome = acc.name if acc else ""

        if receber:
            forma_label = f"A receber · {nome_proprio(p.pessoa)}" if p.pessoa else "A receber"
        elif p.payment_method == "cartao":
            forma_label = f"Cartão {cartao_nome}".strip()
        else:
            forma_label = FORMAS.get(p.payment_method, p.payment_method)

        plans_out.append({
            "id": p.id,
            "tipo": p.tipo,
            "pessoa_tag_id": tags_map.get(_nome_pessoa(p.pessoa)) if receber and p.pessoa else None,
            "pessoa": p.pessoa,
            "descricao": p.description,
            "categorias": [
                {"nome": n, "id": tags_map.get(n), "kind": kinds_map.get(n, "categoria")}
                for n in parse_tags(p.tags_text)
                # Em "receber", o nome da pessoa já aparece no link do plano; não repete aqui
                if not (receber and n == _nome_pessoa(p.pessoa))
            ],
            "forma_label": forma_label,
            "parcela": parte_sua,
            "parcela_total": p.installment_cents,
            "de_terceiro": de_terceiro,
            "parte_sua": parte_sua,
            "total": p.installments_total,
            "pagas": pagas,
            "restantes": restantes,
            "saldo": saldo,
            "desconto": desconto,
            "desconto_recebido": recebido,
            "concluido": concluido,
            "rows": rows,
        })

    plans_out.sort(key=lambda r: (r["concluido"], r["descricao"]))
    return {"plans": plans_out, "saldo_total": saldo_pagar, "saldo_receber": saldo_receber}


def update_plan(
    session: Session,
    plan: InstallmentPlan,
    description: str,
    installment_cents: int,
    due_day: int,
    categorias: str = "",
) -> None:
    """Atualiza o parcelamento. Só as parcelas pendentes são alteradas; as pagas não mudam."""
    plan.description = description.strip()
    plan.installment_cents = installment_cents
    plan.due_day = due_day
    plan.tags_text = ", ".join(_tags_do_plano(plan.tipo, plan.pessoa, categorias))
    session.add(plan)
    session.flush()
    if plan.tipo == "receber":
        nome = _nome_pessoa(plan.pessoa)
        if nome:
            _garantir_pessoa(session, nome)

    pendentes = session.exec(
        select(Transaction).where(
            Transaction.installment_plan_id == plan.id,
            Transaction.status == "pendente",
        )
    ).all()
    for t in pendentes:
        t.description = _descricao(plan, t.installment_n)
        t.amount_cents = installment_cents
        t.due_date = due_in_month(t.due_date.strftime("%Y-%m"), due_day)
        session.add(t)
        session.flush()
        set_tags(session, t, parse_tags(plan.tags_text))


def criar_divisao(
    session: Session,
    plano: InstallmentPlan,
    dividido_cents: int,
    pessoa: str,
    parcela_atual: int,
    categorias: str = "",
    nome: str = "",
) -> InstallmentPlan:
    """Põe uma parte fixa de cada parcela de um parcelado seu a cargo de terceiro.

    Cria um plano a receber com o mesmo cronograma, só com essa parte, a partir da parcela
    atual. O plano seu continua cobrando a parcela inteira (é o que o banco cobra): a fatura
    é que separa a parte de terceiro, e ela sai da sua despesa.
    """
    if plano.tipo != "pagar" or plano.account_id is None:
        raise ValueError("Só dá para dividir uma compra sua no cartão")
    if plano.dividido_cents:
        raise ValueError("Esta compra já tem parte de terceiro")
    if not pessoa.strip():
        raise ValueError("Informe quem vai pagar a parte de terceiro")
    if not 0 < dividido_cents < plano.installment_cents:
        raise ValueError("A parte de terceiro deve ser maior que zero e menor que a parcela")
    twin = create_plan(
        session,
        " ".join(nome.split()) or plano.description,
        "a_receber",
        "",
        dividido_cents,
        plano.installments_total,
        1,
        plano.first_due_month,
        plano.due_day,
        categorias,
        tipo="receber",
        pessoa=pessoa,
        cartao_origem_id=plano.account_id,
    )
    twin.parcela_inicial = parcela_atual
    twin.dividido_de_id = plano.id
    session.add(twin)
    plano.dividido_cents = dividido_cents
    session.add(plano)
    session.flush()
    return twin


def converter_para_receber(
    session: Session,
    plan: InstallmentPlan,
    pessoa: str,
    cartao_origem_id: int,
    current_n: int,
    categorias: str = "",
    nome: str = "",
) -> None:
    """Transforma um parcelado de cartão em a receber. Parcelas já pagas ficam como histórico.

    Com nome, o plano passa a ter esse nome (o da prévia), e não o nome antigo.
    """
    for t in session.exec(select(Transaction).where(Transaction.installment_plan_id == plan.id)).all():
        if t.status == "pendente":
            for link in session.exec(select(TransactionTag).where(TransactionTag.transaction_id == t.id)).all():
                session.delete(link)
            session.delete(t)
        else:
            t.installment_plan_id = None
            t.installment_n = None
            session.add(t)
    session.flush()
    if plan.dividido_cents:
        raise ValueError("Esta compra tem parte de terceiro. Tire a divisão em Parcelados antes")
    plan.tipo = "receber"
    if " ".join(nome.split()):
        plan.description = " ".join(nome.split())
    plan.pessoa = pessoa.strip()
    plan.cartao_origem_id = cartao_origem_id
    plan.account_id = None
    plan.payment_method = "a_receber"
    plan.parcela_inicial = current_n
    plan.generated_until = None
    plan.tags_text = ", ".join(_tags_do_plano("receber", plan.pessoa, categorias or plan.tags_text))
    session.add(plan)
    session.flush()
    nome = _nome_pessoa(plan.pessoa)
    if nome:
        _garantir_pessoa(session, nome)


def editar_divisao(
    session: Session,
    plano: InstallmentPlan,
    description: str,
    installment_cents: int,
    dividido_cents: int,
    due_day: int,
    categorias: str = "",
) -> set[int]:
    """Edita uma compra dividida: valor da parcela, parte de terceiro, dia e nome.

    Atualiza o plano seu, o de terceiro e as parcelas pendentes. Nas faturas, a linha sua
    passa a ser a parcela menos a parte, e a de terceiro passa a ser a parte. Devolve os ids
    das faturas que precisam ser recalculadas.
    """
    from app.models import FaturaItem

    if plano.tipo != "pagar" or not plano.dividido_cents:
        raise ValueError("Esta compra não tem parte de terceiro")
    if not 0 < dividido_cents < installment_cents:
        raise ValueError("A parte de terceiro deve ser maior que zero e menor que a parcela")
    twin = session.exec(select(InstallmentPlan).where(InstallmentPlan.dividido_de_id == plano.id)).first()
    if twin is None:
        raise ValueError("Parte de terceiro não encontrada")

    update_plan(session, plano, description, installment_cents, due_day, categorias)
    plano.dividido_cents = dividido_cents
    session.add(plano)
    update_plan(session, twin, description, dividido_cents, due_day, categorias)

    faturas: set[int] = set()
    for item in session.exec(select(FaturaItem).where(FaturaItem.plan_id == plano.id)).all():
        item.valor_cents = dividido_cents if item.destino == "terceiro" else installment_cents - dividido_cents
        session.add(item)
        faturas.add(item.fatura_id)
    session.flush()
    return faturas


def renomear_plano(session: Session, plan: InstallmentPlan, nome: str) -> None:
    """Muda o nome do parcelado e o das parcelas ainda não pagas. As pagas ficam como histórico."""
    nome = " ".join(nome.split())
    if not nome:
        return
    plan.description = nome
    session.add(plan)
    for t in session.exec(select(Transaction).where(Transaction.installment_plan_id == plan.id)).all():
        if t.status == "pendente" and t.installment_n:
            t.description = _descricao(plan, t.installment_n)
            session.add(t)


def delete_plan(session: Session, plan: InstallmentPlan) -> None:
    """Apaga as parcelas pendentes. As já pagas ficam como histórico, sem vínculo.

    Apaga também o plano a receber da parte de terceiro, se a compra estiver dividida.
    """
    for twin in session.exec(
        select(InstallmentPlan).where(InstallmentPlan.dividido_de_id == plan.id)
    ).all():
        delete_plan(session, twin)
    if plan.dividido_de_id:
        origem = session.get(InstallmentPlan, plan.dividido_de_id)
        if origem is not None:
            origem.dividido_cents = 0
            session.add(origem)
    for t in session.exec(
        select(Transaction).where(Transaction.installment_plan_id == plan.id)
    ).all():
        if t.status == "pendente":
            for link in session.exec(
                select(TransactionTag).where(TransactionTag.transaction_id == t.id)
            ).all():
                session.delete(link)
            session.delete(t)
        else:
            t.installment_plan_id = None
            t.installment_n = None
            session.add(t)
    for desconto in session.exec(
        select(DescontoAntecipacao).where(DescontoAntecipacao.plan_id == plan.id)
    ).all():
        session.delete(desconto)
    session.flush()
    session.delete(plan)


def garantir_parcela(session: Session, plan: InstallmentPlan, n: int) -> Transaction | None:
    """Parcela n do plano, criada se ainda não existir. None quando o mês dela já passou."""
    tx = session.exec(
        select(Transaction).where(
            Transaction.installment_plan_id == plan.id,
            Transaction.installment_n == n,
        )
    ).first()
    if tx is not None:
        return tx
    m = add_months(plan.first_due_month, n - 1)
    if m < current_month():
        return None
    receber = plan.tipo == "receber"
    tx = Transaction(
        description=_descricao(plan, n),
        amount_cents=plan.installment_cents,
        due_date=due_in_month(m, plan.due_day),
        kind="receita" if receber else "despesa",
        reembolso=receber,
        account_id=plan.account_id,
        installment_plan_id=plan.id,
        installment_n=n,
        status="pendente",
    )
    session.add(tx)
    session.flush()
    set_tags(session, tx, parse_tags(plan.tags_text))
    return tx


def quitar_uma_parcela(session: Session, plan: InstallmentPlan, n: int, data_pagto: date) -> bool:
    """Marca só a parcela n como paga, na data dada (adiantamento). Devolve True se mudou agora."""
    tx = garantir_parcela(session, plan, n)
    if tx is None or tx.status == "pago":
        return False
    tx.status = "pago"
    tx.paid_date = data_pagto
    session.add(tx)
    session.flush()
    return True


def quitar_parcelamento(session: Session, plan: InstallmentPlan) -> int:
    """Marca todas as parcelas que faltam como pagas (ou recebidas), sem esperar o vencimento.

    Usado quando você já pagou o restante (ex.: adiantou parcelas). Cria as parcelas que ainda
    não existem a partir do mês atual. Parcelas de meses anteriores ao atual já contam como
    pagas, então não são criadas. Devolve quantas parcelas foram quitadas agora.
    """
    base = current_month()
    hoje = date.today()
    receber = plan.tipo == "receber"
    inicio = plan.parcela_inicial if receber else 1
    existentes = {
        t.installment_n: t
        for t in session.exec(select(Transaction).where(Transaction.installment_plan_id == plan.id)).all()
    }
    quitadas = 0
    for n in range(inicio, plan.installments_total + 1):
        m = add_months(plan.first_due_month, n - 1)
        tx = existentes.get(n)
        if tx is None:
            if m < base:
                continue
            tx = Transaction(
                description=_descricao(plan, n),
                amount_cents=plan.installment_cents,
                due_date=due_in_month(m, plan.due_day),
                kind="receita" if receber else "despesa",
                reembolso=receber,
                account_id=plan.account_id,
                installment_plan_id=plan.id,
                installment_n=n,
                status="pendente",
            )
            session.add(tx)
            session.flush()
            set_tags(session, tx, parse_tags(plan.tags_text))
        if tx.status != "pago":
            tx.status = "pago"
            tx.paid_date = hoje
            session.add(tx)
            quitadas += 1
    session.flush()
    return quitadas


def desconto_antecipacao(parcelas: list[tuple[date, int]], hoje: date, taxa_pct: float) -> int:
    """Soma do desconto (em centavos) de quitar antes do vencimento as parcelas (vencimento, valor)."""
    taxa = taxa_pct / 100
    total = 0
    for vencimento, valor in parcelas:
        dias = (vencimento - hoje).days
        if dias <= 0:
            continue
        presente = valor * (1 + taxa) ** (-dias / 365)
        total += round(valor - presente)
    return total
