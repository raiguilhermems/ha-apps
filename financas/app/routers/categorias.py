"""Categorias (antigas tags): lista, criar, editar, excluir e relatório mensal."""

from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlmodel import Session, select

from app.db import get_session
from app.services.cartoes import _nome_tag_cartao, nomes_exibidos_dos_cartoes
from app.services.charts import categoria_mensal, totais_grafico
from app.services.settings import get_int_setting
from app.models import Account, Tag, TransactionTag
from app.services.parcelados import ids_da_pessoa, renomear_pessoa
from app.services.tags import (
    CATEGORIA,
    PESSOA,
    RECORRENTE,
    parse_tags,
    reservar_categoria,
    transactions_with_tag,
)
from app.services.regras_categoria import remover_de_regras, renomear_em_regras
from app.services.util import add_months, current_month, month_bounds
from app.web import RedirectResponse, templates

router = APIRouter()


def _erro(destino: str, mensagem: str) -> RedirectResponse:
    return RedirectResponse(f"{destino}?erro={quote(mensagem)}", status_code=303)


@router.get("/categorias")
def tags_page(
    request: Request,
    erro: str | None = None,
    ok: str | None = None,
    session: Session = Depends(get_session),
):
    tags = session.exec(select(Tag).order_by(Tag.name)).all()
    pessoas = [t for t in tags if t.kind == PESSOA]
    recorrentes = [t for t in tags if t.kind == RECORRENTE]
    nomes_cartoes = {
        _nome_tag_cartao(c.name) for c in session.exec(select(Account).where(Account.type == "cartao")).all()
    }
    cartoes = [t for t in tags if t.kind not in (PESSOA, RECORRENTE) and t.name in nomes_cartoes]
    categorias = [t for t in tags if t.kind not in (PESSOA, RECORRENTE) and t.name not in nomes_cartoes]
    return templates.TemplateResponse(
        request,
        "tags.html",
        {
            "pessoas": pessoas,
            "recorrentes": recorrentes,
            "categorias": categorias,
            "cartoes": cartoes,
            "nomes_cartao": nomes_exibidos_dos_cartoes(session),
            "erro": erro,
            "ok": ok,
        },
    )


@router.get("/tags")
def tags_antigo():
    return RedirectResponse("/categorias", status_code=303)


@router.post("/categorias")
def create_tag(
    name: str = Form(...),
    tipo: str = Form("categoria"),
    session: Session = Depends(get_session),
):
    names = parse_tags(name)
    if not names:
        return _erro("/categorias", "Informe um nome para a categoria.")
    if tipo not in (CATEGORIA, PESSOA):
        return _erro("/categorias", "Tipo inválido.")
    # Mesma regra de nome único do resto do app: não reaproveita nome de outro tipo
    permitidos = ids_da_pessoa(session, names[0]) if tipo == PESSOA else set()
    rotulo = "a pessoa" if tipo == PESSOA else "uma categoria"
    try:
        tag = reservar_categoria(session, names[0], tipo, permitidos, rotulo)
    except ValueError as e:
        session.rollback()
        return _erro("/categorias", str(e))
    session.add(tag)
    session.commit()
    return RedirectResponse("/categorias?ok=criada", status_code=303)


@router.post("/categorias/{tag_id}/atualizar")
def update_tag(
    tag_id: int,
    name: str = Form(...),
    tipo: str | None = Form(None),
    session: Session = Depends(get_session),
):
    destino = f"/categorias/{tag_id}/editar"
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="Categoria não encontrada")
    if tag.kind == RECORRENTE:
        return _erro(destino, "Esta categoria vem de uma recorrência. Edite o nome e o tipo na aba Recorrentes.")
    kind_antes, nome_antigo = tag.kind, tag.name
    names = parse_tags(name)
    if not names:
        return _erro(destino, "Informe um nome para a categoria.")
    clash = session.exec(select(Tag).where(Tag.name == names[0], Tag.id != tag.id)).first()
    if clash:
        return _erro(destino, "Já existe uma categoria com esse nome.")
    if tipo is not None:
        if tipo not in (CATEGORIA, PESSOA):
            return _erro(destino, "Tipo inválido.")
        if tag.kind == PESSOA and tipo != PESSOA:
            return _erro(destino, "Pessoa é definida pelas compras a receber e não pode virar categoria.")
        if tipo == PESSOA and tag.kind != PESSOA:
            try:
                reservar_categoria(session, tag.name, PESSOA, ids_da_pessoa(session, tag.name), "a pessoa")
            except ValueError as e:
                session.rollback()
                return _erro(destino, str(e))
    try:
        if tag.kind == PESSOA and names[0] != tag.name:
            renomear_pessoa(session, tag, name)
        else:
            tag.name = names[0]
    except ValueError as e:
        session.rollback()
        return _erro(destino, str(e))
    # Regras que citam a categoria acompanham o novo nome, ou saem dela se virou pessoa
    if kind_antes == CATEGORIA:
        if tag.kind == PESSOA:
            remover_de_regras(session, nome_antigo)
        elif tag.name != nome_antigo:
            renomear_em_regras(session, nome_antigo, tag.name)
    session.add(tag)
    session.commit()
    return RedirectResponse("/categorias?ok=salva", status_code=303)


@router.post("/categorias/{tag_id}/excluir")
def delete_tag(tag_id: int, session: Session = Depends(get_session)):
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="Categoria não encontrada")
    if tag.kind == RECORRENTE:
        return _erro("/categorias", "Esta categoria vem de uma recorrência. Exclua a recorrência para removê-la.")
    for link in session.exec(select(TransactionTag).where(TransactionTag.tag_id == tag.id)).all():
        session.delete(link)
    if tag.kind == CATEGORIA:
        remover_de_regras(session, tag.name)
    session.delete(tag)
    session.commit()
    return RedirectResponse("/categorias?ok=excluida", status_code=303)


@router.get("/categorias/{tag_id}")
def tag_report(tag_id: int, request: Request, mes: str | None = None, session: Session = Depends(get_session)):
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="Categoria não encontrada")
    ref = mes or current_month()
    antes = get_int_setting(session, "grafico_antes", 1, 24)
    depois = get_int_setting(session, "grafico_depois", 0, 12)
    start, end = month_bounds(ref)
    rows = []
    receitas = 0
    despesas = 0
    a_receber = 0
    for t in transactions_with_tag(session, tag.id, start, end):
        acc = session.get(Account, t.account_id) if t.account_id else None
        rows.append({"tx": t, "conta": acc.name if acc else "—"})
        if t.kind == "receita" and t.reembolso:
            a_receber += t.amount_cents
        elif t.kind == "receita":
            receitas += t.amount_cents
        elif t.kind == "despesa":
            despesas += t.amount_cents
    grafico = categoria_mensal(session, tag.id, ref, antes, depois)
    nomes_cartao = nomes_exibidos_dos_cartoes(session)
    return templates.TemplateResponse(
        request,
        "tag_detalhe.html",
        {
            "tag": tag,
            "ref": ref,
            "prev": add_months(ref, -1),
            "next": add_months(ref, 1),
            "rows": rows,
            "receitas": receitas,
            "despesas": despesas,
            "a_receber": a_receber,
            "today": date.today(),
            "grafico": grafico,
            "e_cartao": tag.id in nomes_cartao,
            "nome_cartao": nomes_cartao.get(tag.id, ""),
            "antes": antes,
            "soma6": totais_grafico(grafico),
        },
    )


@router.get("/categorias/{tag_id}/editar")
def editar_categoria_page(
    tag_id: int,
    request: Request,
    erro: str | None = None,
    session: Session = Depends(get_session),
):
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="Categoria não encontrada")
    return templates.TemplateResponse(request, "editar_categoria.html", {"tag": tag, "erro": erro})
