"""Importação da fatura do Nubank: envio do OFX, prévia e gravação."""

from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlmodel import Session, select

from app.db import get_session
from app.models import Account, Tag
from app.services.cartoes import buscar_por_nome, criar, lancar_fatura, listar, validar_novo, vencimento_fatura
from app.services.fatura_nubank import (
    DescontoLinha,
    decodifica,
    EstornoLinha,
    LinhaFatura,
    ler_descontos,
    ler_estornos,
    ler_fatura_completa,
    ler_saldo,
    limpa_nome,
)
from app.services.importacao import (
    analisar_fatura,
    diferenca_total,
    total_do_arquivo,
    estornos_previa,
    gravar,
    marcar_possiveis_estornos,
    secoes_previa,
    sem_pessoa,
)
from app.services.tags import validar_categorias_livres
from app.services.util import campo_brl, parse_brl
from app.web import RedirectResponse, templates

router = APIRouter()

MESES = [
    (1, "janeiro"), (2, "fevereiro"), (3, "março"), (4, "abril"),
    (5, "maio"), (6, "junho"), (7, "julho"), (8, "agosto"),
    (9, "setembro"), (10, "outubro"), (11, "novembro"), (12, "dezembro"),
]


def _volta(mensagem: str) -> RedirectResponse:
    return RedirectResponse(f"/cartoes/importar?erro={quote(mensagem)}", status_code=303)


def _reais_opcional(valor: str) -> int:
    """Valor em reais digitado na prévia; vazio vira zero."""
    valor = valor.strip()
    return parse_brl(valor) if valor else 0


def _escolher_cartao(
    session: Session, cartao_id: str, novo_nome: str, novo_dia: str, novo_fechamento: str = ""
) -> tuple[str, int, int | None]:
    """Devolve (nome, dia de vencimento, dia de fechamento) do cartão escolhido. Não grava nada no banco."""
    if cartao_id.strip():
        try:
            cartao = session.get(Account, int(cartao_id))
        except ValueError:
            cartao = None
        if cartao is None or cartao.type != "cartao":
            raise ValueError("Cartão não encontrado")
        if cartao.dia_pagamento is None:
            raise ValueError("Este cartão não tem dia de pagamento. Edite-o na aba Cartões.")
        return cartao.name, cartao.dia_pagamento, cartao.dia_fechamento
    if novo_nome.strip():
        dia = novo_dia.strip()
        fech = novo_fechamento.strip()
        if not fech:
            raise ValueError("Informe o dia de fechamento do cartão novo")
        nome = validar_novo(session, novo_nome, int(dia) if dia else None, int(fech))
        return nome, int(dia), int(fech)
    raise ValueError("Escolha um cartão da lista ou preencha os dados de um cartão novo")


@router.get("/cartoes/importar")
def importar_page(request: Request, erro: str | None = None, session: Session = Depends(get_session)):
    hoje = date.today()
    return templates.TemplateResponse(
        request,
        "importar_fatura.html",
        {
            "cartoes": listar(session),
            "erro": erro,
            "meses": MESES,
            "anos": list(range(hoje.year - 1, hoje.year + 3)),
            "mes_atual_num": hoje.month,
            "ano_atual": hoje.year,
        },
    )


def _contexto_previa(
    session: Session,
    conteudo: bytes,
    nome_cartao: str,
    vencimento: date,
    total_cents: int,
    dia_novo: str | None,
    fechamento_novo: str | None,
) -> dict:
    """Tudo o que a tela de prévia precisa, a partir do OFX. Não grava nada."""
    linhas: list[LinhaFatura] = ler_fatura_completa(conteudo)
    descontos: list[DescontoLinha] = ler_descontos(conteudo)
    estornos: list[EstornoLinha] = ler_estornos(conteudo)
    analise = analisar_fatura(session, linhas, nome_cartao, vencimento, descontos)
    previa = analise["previa"]
    for n, r in enumerate(previa):
        r["i"] = n
    marcar_possiveis_estornos(previa, estornos)
    pessoas = [t.name for t in session.exec(select(Tag).where(Tag.kind == "pessoa").order_by(Tag.name)).all()]
    return {
        "previa": previa,
        "secoes": secoes_previa(previa),
        "cartao": nome_cartao,
        "vencimento": vencimento,
        "dia_novo": dia_novo,
        "fechamento_novo": fechamento_novo,
        "pessoas": pessoas,
        "total_cents": total_cents,
        "total_texto": campo_brl(total_cents),
        "soma_cents": total_do_arquivo(linhas, descontos, estornos),
        "soma_arquivo": sum(l.valor_cents for l in linhas),
        "soma_descontos": sum(d.valor_cents for d in descontos),
        "soma_estornos": sum(e.valor_cents for e in estornos),
        "avisos": analise["avisos"],
        "estornos": estornos_previa(previa, estornos),
        "diferenca": diferenca_total(linhas, total_cents, descontos, estornos),
        "arquivo_texto": decodifica(conteudo),
    }


def _aplicar_formulario(previa: list[dict], form) -> None:
    """Devolve à prévia o que foi digitado, para não perder nada quando a gravação falha."""
    posted = {str(i) for i in form.getlist("indices")}
    for r in previa:
        i = str(r["i"])
        if i not in posted:
            continue
        r["incluir"] = f"incluir_{i}" in form
        r["terceiro"] = f"terceiro_{i}" in form
        r["pessoa"] = str(form.get(f"pessoa_{i}", "")).strip()
        r["nome"] = str(form.get(f"nome_{i}", r["nome"]))
        r["categorias"] = str(form.get(f"categorias_{i}", ""))
        r["dividido_txt"] = str(form.get(f"dividido_{i}", ""))


def _reexibir_previa(request: Request, session: Session, form, mensagem: str):
    """Erro na gravação: mostra a prévia de novo, com o que estava marcado e digitado."""
    arquivo_texto = str(form.get("arquivo_texto", ""))
    cartao = str(form.get("cartao", "")).strip()
    if not arquivo_texto.strip() or not cartao:
        return _volta(mensagem)
    try:
        total_cents = parse_brl(str(form.get("total_fatura", "")))
        vencimento = date.fromisoformat(str(form["vencimento"]))
        dia_novo = str(form.get("dia_novo", "")).strip() or None
        fechamento_novo = str(form.get("fechamento_novo", "")).strip() or None
        ctx = _contexto_previa(
            session, arquivo_texto.encode("utf-8"), cartao, vencimento, total_cents, dia_novo, fechamento_novo
        )
        ctx["terceiro_manual"] = str(form.get("terceiro_manual", "")).strip()
        ctx["pessoa_manual"] = str(form.get("pessoa_manual", "")).strip()
    except (ValueError, KeyError):
        return _volta(mensagem)
    _aplicar_formulario(ctx["previa"], form)
    ctx["secoes"] = secoes_previa(ctx["previa"])
    ctx["erro"] = mensagem
    return templates.TemplateResponse(request, "previa_fatura.html", ctx)


@router.post("/cartoes/importar/previa")
async def importar_previa(
    request: Request,
    arquivo: UploadFile = File(...),
    cartao_id: str = Form(""),
    novo_nome: str = Form(""),
    novo_dia: str = Form(""),
    novo_fechamento: str = Form(""),
    mes_num: str = Form(...),
    ano: str = Form(...),
    session: Session = Depends(get_session),
):
    try:
        conteudo = await arquivo.read()
        linhas: list[LinhaFatura] = ler_fatura_completa(conteudo)
        descontos: list[DescontoLinha] = ler_descontos(conteudo)
        estornos: list[EstornoLinha] = ler_estornos(conteudo)
    except ValueError as e:
        return _volta(f"Não consegui ler este arquivo. Confira se é o OFX da fatura do Nubank. ({e})")
    if not linhas:
        return _volta("Nenhuma compra encontrada neste arquivo.")

    try:
        # O total pré-preenchido é o saldo do arquivo (BALAMT); sem ele, a soma das linhas.
        # Você pode editar o valor na prévia.
        total_cents = ler_saldo(conteudo)
        if total_cents is None:
            total_cents = total_do_arquivo(linhas, descontos, estornos)
        if total_cents <= 0:
            raise ValueError("Não achei o total no arquivo. Confira se é o OFX completo da fatura.")
        mes = f"{int(ano):04d}-{int(mes_num):02d}"
        nome_cartao, dia_pagamento, dia_fech = _escolher_cartao(session, cartao_id, novo_nome, novo_dia, novo_fechamento)
        vencimento = vencimento_fatura(mes, dia_pagamento)
    except ValueError as e:
        session.rollback()
        return _volta(str(e))

    # Cartão novo só é gravado na confirmação; o dia vai junto para criá-lo lá.
    dia_novo = dia_pagamento if not cartao_id.strip() else None
    fechamento_novo = dia_fech if not cartao_id.strip() else None
    ctx = _contexto_previa(session, conteudo, nome_cartao, vencimento, total_cents, dia_novo, fechamento_novo)
    ctx["terceiro_manual"] = ""
    ctx["pessoa_manual"] = ""
    ctx["total_do_arquivo"] = ler_saldo(conteudo) is not None
    return templates.TemplateResponse(request, "previa_fatura.html", ctx)


@router.post("/cartoes/importar/confirmar")
async def importar_confirmar(request: Request, session: Session = Depends(get_session)):
    # Cada linha da prévia manda vários campos; o limite padrão (1000) é baixo para uma fatura inteira
    form = await request.form(max_fields=50000)
    cartao = str(form.get("cartao", "")).strip()
    if not cartao:
        return _volta("Cartão não informado")
    vencimento = date.fromisoformat(str(form["vencimento"]))
    try:
        total_cents = parse_brl(str(form.get("total_fatura", "")))
    except ValueError:
        return _reexibir_previa(request, session, form, "Total da fatura inválido. Use o formato 1.234,56. Nada foi gravado.")
    if total_cents <= 0:
        return _reexibir_previa(request, session, form, "O total da fatura deve ser maior que zero. Nada foi gravado.")
    terceiro_manual_cents = _reais_opcional(str(form.get("terceiro_manual", "")))
    pessoa_manual = str(form.get("pessoa_manual", "")).strip()
    if terceiro_manual_cents > 0 and not pessoa_manual:
        return _reexibir_previa(request, session, form, "Informe quem pagou o valor à mão. Nada foi gravado.")
    if terceiro_manual_cents > total_cents:
        return _reexibir_previa(request, session, form, "O valor de terceiro à mão é maior que o total da fatura. Nada foi gravado.")

    itens = []
    for i in form.getlist("indices"):
        i = str(i)
        original = str(form[f"original_{i}"])
        linha = LinhaFatura(
            data=date.fromisoformat(str(form[f"data_{i}"])),
            nome_original=original,
            nome=limpa_nome(original),
            parcela=int(str(form.get(f"n_{i}", "0") or 0)),
            total=int(str(form.get(f"total_{i}", "0") or 0)),
            valor_cents=int(str(form[f"valor_{i}"])),
            parcelado=str(form.get(f"tipo_{i}", "parcelado")) == "parcelado",
        )
        terceiro = f"terceiro_{i}" in form
        try:
            # Valor por parcela só vale com "de outra pessoa" marcado; campo escondido é ignorado
            dividido = _reais_opcional(str(form.get(f"dividido_{i}", ""))) if terceiro else 0
        except ValueError:
            return _reexibir_previa(
                request, session, form, f"Parte de terceiro inválida em {original}. Use o formato 100,00. Nada foi gravado."
            )
        itens.append(
            {
                "linha": linha,
                "status": str(form[f"status_{i}"]),
                # Marcar "de outra pessoa" já cadastra a compra
                "incluir": f"incluir_{i}" in form or terceiro,
                "atualizar": f"atualizar_{i}" in form,
                "plano_id": str(form.get(f"plano_{i}", "")) or None,
                "grupo": str(form.get(f"grupo_{i}", "")) or None,
                "desconto_cents": int(str(form.get(f"desconto_{i}", "0") or 0)),
                "nome": str(form.get(f"nome_{i}", "")).strip() or linha.nome,
                "categorias": str(form.get(f"categorias_{i}", "")),
                "terceiro": terceiro,
                "dividido_cents": dividido,
                "pessoa": str(form.get(f"pessoa_{i}", "")).strip(),
            }
        )

    # Valida antes de criar cartão novo ou gravar qualquer coisa
    faltando = sem_pessoa(itens)
    if faltando:
        return _reexibir_previa(
            request, session, form, "Informe quem vai pagar para: " + ", ".join(faltando) + ". Nada foi gravado."
        )

    for item in itens:
        try:
            validar_categorias_livres(session, item["categorias"])
        except ValueError as e:
            return _reexibir_previa(request, session, form, f"{e} Nada foi gravado.")

    dia_novo = str(form.get("dia_novo", "")).strip()
    fechamento_novo = str(form.get("fechamento_novo", "")).strip()
    if dia_novo and buscar_por_nome(session, cartao) is None:
        try:
            criar(session, cartao, int(dia_novo), int(fechamento_novo) if fechamento_novo else None)
        except ValueError as e:
            session.rollback()
            return _reexibir_previa(request, session, form, str(e))
        session.commit()

    try:
        gravar(session, cartao, vencimento, itens, total_cents=total_cents)
        if terceiro_manual_cents > 0:
            conta = buscar_por_nome(session, cartao)
            lancar_fatura(session, conta, vencimento.strftime("%Y-%m"), total_cents, terceiro_manual_cents, pessoa_manual)
            session.commit()
    except ValueError as e:
        session.rollback()
        return _reexibir_previa(request, session, form, str(e))
    return RedirectResponse(f"/cartoes?mes={vencimento.strftime('%Y-%m')}&ok=importada", status_code=303)
