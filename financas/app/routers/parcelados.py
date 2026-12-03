"""Parcelados: cartão, boleto, carnê e financiamento."""

from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlmodel import Session, select

from app.db import get_session
from app.models import Account, InstallmentPlan, Transaction
from app.services.charts import parcelas_mensal
from app.services.parcelados import (
    FORMAS,
    create_plan,
    generate_installments,
    quitar_parcelamento,
    schedule_summaries,
    update_plan,
)
from app.services.cartoes import apagar_parcelado, buscar_por_nome
from app.services.settings import get_setting
from app.services.tags import validar_categorias_livres
from app.routers.importacao import MESES
from app.services.util import current_month, parse_brl
from app.web import RedirectResponse, templates

router = APIRouter()


def _erro(mensagem: str, destino: str = "/parcelados") -> RedirectResponse:
    return RedirectResponse(f"{destino}?erro={quote(mensagem)}", status_code=303)


@router.get("/parcelados")
def parcelados_page(
    request: Request,
    erro: str | None = None,
    ok: str | None = None,
    criadas: int | None = None,
    atualizadas: int | None = None,
    session: Session = Depends(get_session),
):
    data = schedule_summaries(session)
    plans_pagar = [p for p in data["plans"] if p["tipo"] == "pagar"]
    plans_receber = [p for p in data["plans"] if p["tipo"] == "receber"]
    cards = session.exec(select(Account).where(Account.type == "cartao")).all()
    hoje = date.today()
    return templates.TemplateResponse(
        request,
        "parcelados.html",
        {
            "plans_pagar": plans_pagar,
            "plans_receber": plans_receber,
            "saldo_total": data["saldo_total"],
            "saldo_receber": data["saldo_receber"],
            "cards": cards,
            "ref": current_month(),
            "meses": MESES,
            "anos": list(range(hoje.year - 1, hoje.year + 3)),
            "mes_atual_num": hoje.month,
            "ano_atual": hoje.year,
            "erro": erro,
            "ok": ok,
            "criadas": criadas,
            "atualizadas": atualizadas,
            "dia_padrao": int(get_setting(session, "dia_padrao")),
            "graficos": parcelas_mensal(session),
        },
    )


@router.post("/parcelados")
def create_installment(
    description: str = Form(...),
    payment_method: str = Form(...),
    card_name: str = Form(""),
    amount: str = Form(...),
    total: int = Form(...),
    current_n: int = Form(...),
    mes_num: str = Form(...),
    ano: str = Form(...),
    due_day: int = Form(...),
    categorias: str = Form(""),
    session: Session = Depends(get_session),
):
    if payment_method not in ("cartao", "boleto", "carne", "financiamento", "outro"):
        return RedirectResponse("/parcelados?erro=forma", status_code=303)
    if payment_method == "cartao" and not card_name.strip():
        return RedirectResponse("/parcelados?erro=cartao", status_code=303)
    if payment_method == "cartao" and buscar_por_nome(session, card_name) is None:
        return RedirectResponse("/parcelados?erro=cartao", status_code=303)
    if total < 1 or not 1 <= current_n <= total:
        return RedirectResponse("/parcelados?erro=parcela", status_code=303)
    if not 0 <= due_day <= 31:
        return RedirectResponse("/parcelados?erro=dia", status_code=303)
    try:
        current_ref = f"{int(ano):04d}-{int(mes_num):02d}"
    except ValueError:
        return RedirectResponse("/parcelados?erro=mes", status_code=303)
    try:
        validar_categorias_livres(session, categorias)
        create_plan(
            session,
            description,
            payment_method,
            card_name,
            parse_brl(amount),
            total,
            current_n,
            current_ref,
            due_day,
            categorias,
        )
    except ValueError as e:
        session.rollback()
        return _erro(str(e))
    session.commit()
    generate_installments(session)
    return RedirectResponse("/parcelados", status_code=303)


@router.post("/parcelados/tx/{tx_id}/pagar")
def toggle_installment_paid(tx_id: int, session: Session = Depends(get_session)):
    tx = session.get(Transaction, tx_id)
    if tx is None or tx.installment_plan_id is None:
        raise HTTPException(status_code=404, detail="Parcela não encontrada")
    if tx.status == "pendente":
        tx.status = "pago"
        tx.paid_date = date.today()
    else:
        tx.status = "pendente"
        tx.paid_date = None
    session.add(tx)
    session.commit()
    return RedirectResponse("/parcelados", status_code=303)


@router.post("/parcelados/{plan_id}/excluir")
def delete_installment(plan_id: int, session: Session = Depends(get_session)):
    plan = session.get(InstallmentPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Parcelamento não encontrado")
    try:
        apagar_parcelado(session, plan)
    except ValueError as e:
        session.rollback()
        return _erro(str(e))
    session.commit()
    return RedirectResponse("/parcelados", status_code=303)


@router.get("/parcelados/{plan_id}/editar")
def editar_parcelado_page(
    plan_id: int,
    request: Request,
    erro: str | None = None,
    session: Session = Depends(get_session),
):
    plan = session.get(InstallmentPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Parcelamento não encontrado")
    cartao = ""
    if plan.account_id:
        conta = session.get(Account, plan.account_id)
        cartao = conta.name if conta else ""
    return templates.TemplateResponse(
        request,
        "editar_parcelado.html",
        {
            "plan": plan,
            "forma": FORMAS.get(plan.payment_method, plan.payment_method),
            "cartao": cartao,
            "categorias": plan.tags_text,
            "erro": erro,
        },
    )


@router.post("/parcelados/{plan_id}/editar")
def editar_parcelado(
    plan_id: int,
    description: str = Form(...),
    amount: str = Form(...),
    due_day: int = Form(...),
    categorias: str = Form(""),
    dividido: str = Form(""),
    session: Session = Depends(get_session),
):
    plan = session.get(InstallmentPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Parcelamento não encontrado")
    destino = f"/parcelados/{plan_id}/editar"
    if not 0 <= due_day <= 31:
        return _erro("Dia do vencimento inválido.", destino)
    try:
        validar_categorias_livres(session, categorias)
        if plan.dividido_cents:
            from app.models import FaturaCartao
            from app.services.cartoes import recalcular
            from app.services.parcelados import editar_divisao

            parte = parse_brl(dividido) if dividido.strip() else plan.dividido_cents
            faturas = editar_divisao(session, plan, description, parse_brl(amount), parte, due_day, categorias)
            cartao = session.get(Account, plan.account_id) if plan.account_id else None
            for fatura_id in faturas:
                fatura = session.get(FaturaCartao, fatura_id)
                if fatura is not None and cartao is not None:
                    recalcular(session, cartao, fatura)
        else:
            update_plan(session, plan, description, parse_brl(amount), due_day, categorias)
    except ValueError as e:
        session.rollback()
        return _erro(str(e), destino)
    session.commit()
    return RedirectResponse("/parcelados?ok=editado", status_code=303)


@router.post("/parcelados/{plan_id}/quitar")
def quitar_parcelado(plan_id: int, session: Session = Depends(get_session)):
    plan = session.get(InstallmentPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Parcelamento não encontrado")
    quitar_parcelamento(session, plan)
    session.commit()
    return RedirectResponse("/parcelados?ok=quitado", status_code=303)
