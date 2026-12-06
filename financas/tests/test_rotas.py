"""Garante que a divisão em routers não perdeu nenhuma rota nem mudou caminhos."""

from app.main import app

ROTAS_ESPERADAS = {
    ("GET", "/"),
    ("POST", "/lancamentos"),
    ("GET", "/lancamentos/{tx_id}/editar"),
    ("POST", "/lancamentos/{tx_id}/editar"),
    ("POST", "/transacoes/{tx_id}/pagar"),
    ("POST", "/transacoes/{tx_id}/excluir"),
    ("GET", "/parcelados"),
    ("POST", "/parcelados"),
    ("POST", "/parcelados/tx/{tx_id}/pagar"),
    ("POST", "/parcelados/{plan_id}/excluir"),
    ("POST", "/parcelados/{plan_id}/quitar"),
    ("GET", "/parcelados/{plan_id}/editar"),
    ("POST", "/parcelados/{plan_id}/editar"),
    ("GET", "/cartoes/importar"),
    ("POST", "/cartoes/importar/previa"),
    ("POST", "/cartoes/importar/confirmar"),
    ("GET", "/categorias"),
    ("GET", "/tags"),
    ("POST", "/categorias"),
    ("POST", "/categorias/{tag_id}/atualizar"),
    ("POST", "/categorias/{tag_id}/excluir"),
    ("GET", "/categorias/{tag_id}"),
    ("GET", "/categorias/{tag_id}/editar"),
    ("GET", "/categorias/regras"),
    ("POST", "/categorias/regras"),
    ("GET", "/categorias/regras/testar"),
    ("GET", "/categorias/regras/{regra_id}/editar"),
    ("POST", "/categorias/regras/{regra_id}/atualizar"),
    ("POST", "/categorias/regras/{regra_id}/ativar"),
    ("POST", "/categorias/regras/{regra_id}/excluir"),
    ("GET", "/recorrentes"),
    ("POST", "/recorrentes"),
    ("GET", "/recorrentes/{rule_id}/editar"),
    ("POST", "/recorrentes/{rule_id}/editar"),
    ("POST", "/recorrentes/{rule_id}/ativar"),
    ("POST", "/recorrentes/{rule_id}/excluir"),
    ("GET", "/cartoes"),
    ("POST", "/cartoes"),
    ("POST", "/cartoes/{cartao_id}/atualizar"),
    ("POST", "/cartoes/{cartao_id}/excluir"),
    ("POST", "/cartoes/{cartao_id}/fatura"),
    ("POST", "/cartoes/{cartao_id}/fatura/excluir"),
    ("GET", "/cartoes/{cartao_id}/fatura/editar"),
    ("POST", "/cartoes/{cartao_id}/fatura/editar"),
    ("GET", "/investimentos"),
    ("POST", "/investimentos"),
    ("GET", "/investimentos/{inv_id}"),
    ("POST", "/investimentos/{inv_id}/valor"),
    ("POST", "/investimentos/{inv_id}/editar"),
    ("POST", "/investimentos/{inv_id}/excluir"),
    ("GET", "/configuracoes"),
    ("GET", "/configuracoes/backup"),
    ("POST", "/configuracoes/importar"),
    ("POST", "/configuracoes/apagar"),
    ("POST", "/configuracoes/dia_padrao"),
    ("POST", "/configuracoes/grafico"),
    ("POST", "/configuracoes/taxa")
}


def test_todas_as_rotas_continuam_registradas():
    schema = app.openapi()
    registradas = {
        (metodo.upper(), caminho)
        for caminho, operacoes in schema["paths"].items()
        for metodo in operacoes
    }
    assert registradas == ROTAS_ESPERADAS
