"""Regras de categoria: tela, cadastro, edição, pausa, exclusão e teste de nome.

Este router é registrado antes de `categorias`, porque `/categorias/regras` precisa ganhar de
`/categorias/{tag_id}`. Se a ordem mudar, a tela de regras passa a responder 422.
"""

from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlmodel import Session, select

from app.db import get_session
from app.models import RegraCategoria, Tag
from app.services.regras_categoria import (
    CONTEM,
    OPERADORES,
    atualizar_regra,
    criar_regra,
    nomes_cartoes,
    regras_ativas,
    resultado_do_nome,
)
from app.services.tags import CATEGORIA, parse_tags
from app.web import RedirectResponse, templates

router = APIRouter()

PAGINA = "/categorias/regras"


def _erro(mensagem: str) -> RedirectResponse:
    return RedirectResponse(f"{PAGINA}?erro={quote(mensagem)}", status_code=303)


def _ok(codigo: str, aviso: str | None = None) -> RedirectResponse:
    url = f"{PAGINA}?ok={codigo}"
    if aviso:
        url += f"&aviso={quote(aviso)}"
    return RedirectResponse(url, status_code=303)


def _categorias_disponiveis(session: Session) -> list[str]:
    cartoes = nomes_cartoes(session)
    return [
        t.name
        for t in session.exec(select(Tag).where(Tag.kind == CATEGORIA).order_by(Tag.name)).all()
        if t.name not in cartoes
    ]


def _renderiza(
    request: Request,
    session: Session,
    categoria: str | None,
    nome: str | None,
    erro: str | None,
    ok: str | None,
    aviso: str | None,
):
    todas = session.exec(select(RegraCategoria).order_by(RegraCategoria.padrao)).all()
    filtro = parse_tags(categoria)[0] if categoria and parse_tags(categoria) else None
    regras = [r for r in todas if filtro in parse_tags(r.categorias)] if filtro else todas
    teste = resultado_do_nome(nome, regras_ativas(session)) if nome and nome.strip() else None
    return templates.TemplateResponse(
        request,
        "regras_categoria.html",
        {
            "regras": regras,
            "filtro": filtro,
            "operadores": OPERADORES,
            "padrao_operador": CONTEM,
            "categorias_disponiveis": _categorias_disponiveis(session),
            "nome_teste": nome or "",
            "teste": teste,
            "erro": erro,
            "ok": ok,
            "aviso": aviso,
        },
    )


@router.get("/categorias/regras")
def regras_page(
    request: Request,
    categoria: str | None = None,
    erro: str | None = None,
    ok: str | None = None,
    aviso: str | None = None,
    session: Session = Depends(get_session),
):
    return _renderiza(request, session, categoria, None, erro, ok, aviso)


@router.get("/categorias/regras/testar")
def regras_testar(
    request: Request,
    nome: str = "",
    categoria: str | None = None,
    session: Session = Depends(get_session),
):
    return _renderiza(request, session, categoria, nome, None, None, None)


@router.post("/categorias/regras")
def criar_regra_route(
    padrao: str = Form(""),
    operador: str = Form(CONTEM),
    categorias: str = Form(""),
    session: Session = Depends(get_session),
):
    try:
        aviso = criar_regra(session, padrao, operador, categorias)
    except ValueError as e:
        session.rollback()
        return _erro(str(e))
    session.commit()
    return _ok("criada", aviso)


@router.get("/categorias/regras/{regra_id}/editar")
def editar_regra_page(
    regra_id: int,
    request: Request,
    erro: str | None = None,
    session: Session = Depends(get_session),
):
    regra = session.get(RegraCategoria, regra_id)
    if regra is None:
        raise HTTPException(status_code=404, detail="Regra não encontrada")
    return templates.TemplateResponse(
        request,
        "editar_regra_categoria.html",
        {
            "regra": regra,
            "operadores": OPERADORES,
            "categorias_disponiveis": _categorias_disponiveis(session),
            "erro": erro,
        },
    )


@router.post("/categorias/regras/{regra_id}/atualizar")
def atualizar_regra_route(
    regra_id: int,
    padrao: str = Form(""),
    operador: str = Form(CONTEM),
    categorias: str = Form(""),
    session: Session = Depends(get_session),
):
    regra = session.get(RegraCategoria, regra_id)
    if regra is None:
        raise HTTPException(status_code=404, detail="Regra não encontrada")
    try:
        aviso = atualizar_regra(session, regra, padrao, operador, categorias)
    except ValueError as e:
        session.rollback()
        # Volta para a própria edição, com o erro, em vez de sair da tela
        return RedirectResponse(f"{PAGINA}/{regra_id}/editar?erro={quote(str(e))}", status_code=303)
    session.commit()
    return _ok("salva", aviso)


@router.post("/categorias/regras/{regra_id}/ativar")
def alternar_regra_route(regra_id: int, session: Session = Depends(get_session)):
    regra = session.get(RegraCategoria, regra_id)
    if regra is None:
        raise HTTPException(status_code=404, detail="Regra não encontrada")
    regra.ativa = not regra.ativa
    session.add(regra)
    session.commit()
    return _ok("ativada" if regra.ativa else "pausada")


@router.post("/categorias/regras/{regra_id}/excluir")
def excluir_regra_route(regra_id: int, session: Session = Depends(get_session)):
    regra = session.get(RegraCategoria, regra_id)
    if regra is None:
        raise HTTPException(status_code=404, detail="Regra não encontrada")
    session.delete(regra)
    session.commit()
    return _ok("excluida")
