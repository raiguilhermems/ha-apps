from datetime import date

from app.models import Tag, Transaction, TransactionTag
from app.services.charts import categoria_mensal


def test_categoria_mensal_soma_por_mes(session):
    tag = Tag(name="mercado")
    session.add(tag)
    session.flush()
    tx = Transaction(
        description="Feira",
        amount_cents=5000,
        due_date=date(2026, 11, 10),
        kind="despesa",
        status="pendente",
    )
    session.add(tx)
    session.flush()
    session.add(TransactionTag(transaction_id=tx.id, tag_id=tag.id))
    session.commit()

    g = categoria_mensal(session, tag.id, "2026-11", antes=1, depois=1)
    assert g["despesas"] == [0, 50.0, 0]
    assert g["receitas"] == [0, 0, 0]
    assert len(g["labels"]) == 3


def test_a_receber_aparece_no_grafico_da_pessoa(session):
    from app.services.charts import soma_categoria_periodo

    tag = Tag(name="Ana", kind="pessoa")
    session.add(tag)
    session.flush()
    tx = Transaction(
        description="Ana · Loja",
        amount_cents=5000,
        due_date=date(2026, 11, 10),
        kind="receita",
        reembolso=True,
        status="pendente",
    )
    session.add(tx)
    session.flush()
    session.add(TransactionTag(transaction_id=tx.id, tag_id=tag.id))
    session.commit()

    g = categoria_mensal(session, tag.id, "2026-11", antes=1, depois=1)
    assert g["a_receber"] == [0, 50.0, 0]
    assert g["receitas"] == [0, 0, 0]
    assert soma_categoria_periodo(session, tag.id, "2026-11", 2)["a_receber"] == 5000


def test_flag_nao_soma_antiga_nao_tira_categoria_do_total(session):
    from app.services.summary import monthly_summary

    tag = Tag(name="mercado", excludes_from_total=True)
    session.add(tag)
    session.flush()
    tx = Transaction(
        description="Feira",
        amount_cents=5000,
        due_date=date(2026, 11, 10),
        kind="despesa",
        status="pendente",
    )
    session.add(tx)
    session.flush()
    session.add(TransactionTag(transaction_id=tx.id, tag_id=tag.id))
    session.commit()

    assert monthly_summary(session, "2026-11")["despesas"]["pendente"] == 5000


def test_totais_do_periodo_batem_com_as_barras(session):
    from app.services.charts import totais_grafico

    g = {
        "labels": ["ago/2026", "set/2026"],
        "receitas": [1.5, 2],
        "despesas": [0, 1],
        "a_receber": [3, 0],
    }
    t = totais_grafico(g)
    assert (t["inicio"], t["fim"]) == ("ago/2026", "set/2026")
    assert (t["receitas"], t["despesas"], t["a_receber"]) == (350, 100, 300)
