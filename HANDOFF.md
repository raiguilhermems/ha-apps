# HANDOFF — FinHome (antes Finanças; app de finanças pessoais para Home Assistant)

Use este arquivo para retomar o projeto em um novo chat. Estado em 15/12/2026 (versão 2026.12.3 publicada; 2026.12.0 a 2026.12.2 também publicadas; próxima versão planejada: prévia de notificações do Nubank por webhook, seção 6a).

## 1. Arquitetura e stack

- **App:** FastAPI + SQLModel/SQLite + Jinja2 + Chart.js 4.4.1 (CDN jsDelivr). Tema escuro.
- **Execução:** add-on do Home Assistant com ingress (sem login próprio). Produção em Raspberry Pi 4 (HAOS). Desenvolvimento em Windows e Linux com `uv`.
- **Repositório:** `github.com/raiguilhermems/ha-apps`, app na pasta `financas/`. Nome do add-on: FinHome, slug `finhome` (desde 2026.11.0; antes era `financas`, e por isso a instalação é nova e o backup é importado). Dados em `/data/finance.db` dentro do add-on.
- **Ícones:** `financas/icon.png` (loja e lista de apps) e `financas/logo.png`. O ícone inline do topo está em `_nav.html`.
- **Versão:** esquema por data (ano.mês.número), por exemplo `2026.11.0`. A versão também fica em `app/web.py` (`APP_VERSION`) e aparece em Configurações. O teste `tests/test_versao.py` confere se é igual à do `config.yaml`.
- **Dinheiro:** sempre em centavos (inteiro). Regime de caixa pela data de vencimento.
- **Routers (uma tela cada):** lancamentos (Início), parcelados, importacao, categorias, recorrentes, cartoes, investimentos, configuracoes.
- **Services:** parcelados, recurring, edit, summary, charts, tags, cartoes, fatura_nubank (leitor do CSV do Nubank), importacao, investimentos, settings, util.
- **Templates de categorias:** `tags.html` (seções Pessoas, Recorrentes e Categorias), `editar_categoria.html`, `tag_detalhe.html` (rota `/categorias/{id}`).
- **Migrações:** leves, via `NEW_COLUMNS` em `db.py`. Tabelas novas são criadas sozinhas pelo `create_all`.
- **Testes:** pytest (`uv run pytest -v`), com banco temporário. Arquivos: `test_seguranca.py`, `test_importacao.py`, `test_parcelados.py`, `test_a_receber.py`, `test_rotas.py`, `test_graficos.py`, entre outros.
- **Porta:** dev em 8000; banco demo em 8001.

## 2. Modelo de categorias (regras vigentes)

Cada nome de categoria é único no banco (`Tag.name` é UNIQUE). O campo `Tag.kind` diz o tipo:

- **categoria:** tipo comum, criado digitando o nome nos lançamentos.
- **pessoa:** quem deve ou deve a você. Agrupa tudo do mesmo nome (receitas a receber e despesas manuais).
- **recorrente:** criada automaticamente a partir de cada recorrência (receita ou despesa). Tem hiperlink e é renomeada junto com a recorrência.
- **Cartão:** cada cartão tem uma categoria comum com o nome dele, mostrada na seção Cartões da aba Categorias (`tags_dos_cartoes`; a tela da categoria mostra "cartão" nesse caso; `nomes_exibidos_dos_cartoes` dá o nome como cadastrado para exibição, enquanto o banco guarda minúsculas; Cartões tem um ícone que leva a ela) (`tag_do_cartao`, `services/cartoes.py`). A despesa da fatura (`recalcular`, `garantir_fatura`) é marcada com ela, e o backfill (`_backfill_categorias_de_cartao`, em `db.py`) faz isso para cartões antigos. Renomear o cartão renomeia a categoria (`_renomear_tag_do_cartao`). O relatório da categoria mostra o valor do cartão mês a mês.

Regras de nome:
- Nome repetido entre categoria, recorrente e pessoa é bloqueado. Não há subtipo com unicidade por tipo+nome.
- Categoria comum com nome de pessoa é promovida a pessoa (se não estiver em uso fora do total).
- Lançamento manual ou digitado (inclusive na importação e nos parcelados) com nome de recorrente é bloqueado, com mensagem e sem gravar nada. Ao editar um lançamento que veio da recorrência, o próprio nome não bloqueia.
- Duas recorrências com o mesmo nome também são bloqueadas.
- Exibição: pessoa com primeira letra de cada palavra maiúscula (`nome_proprio` em `util.py`, filtro `pessoa`); categoria e recorrente em minúsculas. O nome é salvo sempre em minúsculas (`parse_tags`), então a exibição não muda a regra de unicidade.
- Renomear recorrente ou pessoa propaga para categorias, planos e lançamentos pendentes. O histórico segue o id da tag.
- Excluir uma recorrência transforma a categoria dela em categoria comum (mantém o histórico).
- Recorrentes antigas recebem categoria automaticamente em `generate_all` (backfill). Conflitos de nome ficam sem categoria e aparecem marcados como "sem categoria" na tela Recorrentes.
- Edição de recorrente de cartão e de categoria recorrente pela aba Categorias é bloqueada (400), com orientação para editar em Recorrentes.

## 2b. Regras de categoria (2026.12.2)

- **Tabela `regra_categoria`:** `padrao` (como digitado), `operador` (`contem`, `comeca`, `termina`), `categorias` (texto separado por vírgula) e `ativa`. Criada pelo `create_all`, sem migração.
- **Serviço `services/regras_categoria.py`:**
  - comparação com `normaliza` (de `cartoes.py`): minúsculas, sem acento, espaços colapsados;
  - `validar_padrao`: mínimo de 2 letras depois de normalizado;
  - `validar_categorias`: recusa pessoa, recorrente e cartão; cria as categorias que não existem, como categoria comum, checando tudo antes de criar qualquer uma;
  - `criar_regra` e `atualizar_regra` não fazem commit; padrão e operador repetidos geram aviso, sem bloquear;
  - `categorias_para`: soma as categorias das regras ativas que casam, sem repetir;
  - `resultado_do_nome`: a tela de teste. O nome não começa com "test" para o pytest não coletar a função;
  - `renomear_em_regras` e `remover_de_regras`: regra que fica sem categoria é excluída.
- **Aplicação na prévia** (`importacao.py`, `_com_regra`): só preenche campo vazio, em `nova`, `nova_adiantada`, `existente` e `registrada`. `adiantada`, `paga` e `ignorada` não entram.
- **Gravação:**
  - `existente`: o caminho que já existia atualiza o plano quando as categorias mudam (`update_plan`);
  - `registrada` (à vista já lançada): `_preencher_categorias_lancadas` grava em `FaturaItem.categorias` só onde estava vazio. É campo só de registro, não altera totais nem o Início;
  - `adiantada`: categorias do plano não são persistidas nesse caminho. Fora desta versão.
- **Rotas** (`routers/regras_categoria.py`, registrado **antes** de `categorias` no `main.py`, porque `/categorias/regras` não pode cair em `/categorias/{tag_id}`):
  - `GET /categorias/regras` (filtro `?categoria=`), `GET /categorias/regras/testar`, `GET /categorias/regras/{id}/editar`;
  - `POST /categorias/regras`, `POST .../{id}/atualizar`, `POST .../{id}/ativar` (alterna), `POST .../{id}/excluir`.
  - Erro ao editar volta para a própria página de edição, com o aviso.
- **Propagação em `routers/categorias.py`:** `update_tag` (renomear atualiza regras; virar pessoa tira o nome) e `delete_tag` (tira o nome).
- **Telas:** `regras_categoria.html`, `editar_regra_categoria.html`, ícone `regras` em `_macros.html`, ícone ao lado de cada categoria comum e link geral em `tags.html`.
- **Testes:** `tests/test_regras_categoria.py`. `test_rotas.py` inclui as rotas novas. A ordem das rotas é verificada pela ordem das chaves de `app.openapi()["paths"]`.

## 3. Modelo de parcelados (regras vigentes)

- **Plano `pagar`** (padrão): compra de cartão, boleto, carnê, financiamento ou outro. Cada parcela vira despesa. Parcelas de cartão ficam só em Parcelados (já estão na fatura).
- **Plano `receber`** (0.0.20): compra feita no cartão para outra pessoa, que devolve o valor.
  - Campos: `tipo='receber'`, `pessoa`, `parcela_inicial`, `cartao_origem_id`, `account_id = NULL`, `payment_method='a_receber'`.
  - Cada parcela é **receita** sem conta de cartão, entra no mês do recebimento e fica fora da fatura.
  - O nome da pessoa vira **categoria do tipo pessoa** automaticamente.
  - O dia de recebimento padrão é o dia da fatura. Pode ser editado no plano.
- **Importação da fatura (prévia):** "de outra pessoa" aparece em todas as linhas, com campo "Quem paga" quando marcado.
  - Nova: cria o plano a receber.
  - Já cadastrada: converte o parcelado de cartão em a receber. Apaga as parcelas pendentes do cartão; as já pagas viram histórico sem vínculo.
  - Ignorada antes: cadastra como a receber e remove da lista de ignoradas.
  - Se alguma linha estiver marcada sem nome, nada é gravado.
  - Categorias digitadas na prévia são conferidas antes de gravar (nome de recorrente bloqueia, nada é gravado).
- **Tela Parcelados:** seções recolhidas "A receber", "A pagar" e "Concluídos" (esta última, parcelamentos já quitados). Cards: Saldo a pagar, Saldo a receber, Parcelamentos ativos.
- **Desconto por antecipação (2026.11.1):** estimativa mostrada no plano a pagar, com as parcelas dos meses seguintes (o mês atual fica de fora, pois está aberto). Juros compostos com taxa efetiva anual: `valor / (1 + taxa)^(dias/365)`, com `dias` a partir de hoje. Taxa em Configurações (`taxa_desconto`, padrão 10,58). Função `desconto_antecipacao` em `parcelados.py`, que recebe a lista `(vencimento, valor)`. Só compras no cartão (`account_id` preenchido) têm desconto; planos a receber e boleto/carnê não. Com cartão, a parcela da fatura aberta fica de fora (`mes_da_fatura_aberta`).
- **Cadastro e edição de parcelamento:** categorias conferidas da mesma forma. O erro aparece como aviso na própria tela (0.0.22).

## 3b. Fatura de cartão e reembolsos (2026.11.2)

- **Cadastro do cartão:** nome, vencimento (`dia_pagamento`) e fechamento (`dia_fechamento`). Cartões criados por parcela ou recorrência podem vir sem as datas: ficam "cadastro incompleto". A fatura só exige o vencimento (`garantir_fatura`).
- **Fatura do mês** (`FaturaCartao`, `fatura_cartao`, uma por cartão e mês): `total_cents` digitado pelo usuário (nunca vem do CSV), `terceiro_cents` (soma dos itens de terceiro), `liquido_cents` (total menos terceiros, guardado para histórico), `pessoa` (display).
- **Itens da fatura** (`FaturaItem`, `fatura_item`): `kind` = vencimento (à vista), parcelado ou manual (valor de terceiro digitado à mão). `destino` = sua | terceiro; `pessoa` normalizada; `categorias` só para registro; `plan_id` nos parcelados; `data_compra` e `nome_original` para reconhecer duplicados.
- **Recálculo** (`recalcular`, chamado por lançar fatura e pela importação):
  - despesa no Início = líquido (total − todos os itens de terceiro), no vencimento, sem `account_id`;
  - um **reembolso** por pessoa (`Transaction.reembolso = True`, `fatura_id` preenchido), no vencimento, só para itens à vista e manuais de terceiro. Categoria pessoa.
  - parcelado de terceiro não gera reembolso aqui: segue o cronograma do plano a receber (opção a). Mas sai do líquido da fatura.
  - se o reembolso ou a despesa já estiverem pagos/recebidos, a mudança de valor é bloqueada com aviso.
- **Reembolso não é receita:** `monthly_summary` ignora `reembolso`. Motivo: a despesa já é líquida; contar o reembolso como receita contaria o terceiro duas vezes.
- **Migração** (`db._backfill`, roda a cada start, idempotente): parcelas a receber viram reembolso; a receita "pago por terceiro" antiga vira reembolso ligado à fatura; terceiro digitado antes vira item manual; `liquido_cents` é preenchido. Efeito prático: saldos de meses com "pago por terceiro" antigo caem no valor certo (a receita de terceiro deixa de contar).
- **Importação** (`importacao.py`, `previa_fatura.html`): prévia com duas seções. Parcelados (como antes). Compras à vista: "nova", "já lançada" (mesma data, título e valor em item de vencimento do cartão) ou "ignorada antes" (`ImportacaoIgnorada`, total 0). Cada linha marcada pode ser "de outra pessoa". `gravar(..., total_cents)`. Total em branco na prévia: o app soma o CSV (`total_do_csv`: compras, menos estornos e descontos de antecipação); digitado, vale como está. A diferença entre a soma do CSV e o total digitado é só aviso (`diferenca_total`). Pagamento recebido é o único título ignorado; estorno não vira compra, mas diminui o total.
- **Início:** lançamentos da fatura e reembolsos não podem ser editados nem excluídos (`MSG_FATURA`). Aparecem com a etiqueta "fatura".
- **Pagamento** (`alternar_pagamento`): ao pagar a despesa da fatura, quita as despesas pendentes com `account_id` do cartão e vencimento no mês. Desfazer só volta a despesa; as parcelas não são revertidas, de propósito.
- **Excluir fatura:** bloqueada se a despesa ou algum reembolso estiver pago. Apaga itens, reembolsos e despesa. Os parcelados criados pela importação continuam (são do plano).
- **Fechamento:** `fechamento_fatura` usa o mês anterior quando o fechamento cai depois do vencimento no calendário.
- **Campo Terceiros do Início:** removido da tela. `third_party_cents` continua no banco, sem efeito.
- **Edição de compras:** `GET/POST /cartoes/{id}/fatura/editar` (tela `editar_fatura.html`, no padrão da prévia). Uma gravação para a fatura inteira, tudo ou nada. Destino vem do campo Terceiro: nome = de terceiro; em branco = sua. Compra parcelada também se edita aqui (`_editar_parcelado`): pagar → terceiro converte o plano em a receber e atualiza as parcelas pendentes; parcelado de terceiro não volta a ser seu por aqui (erro; exclua em Parcelados). Remover uma compra parcelada pela fatura apaga o parcelado inteiro, com a parte de terceiro (`_editar_parcelado`/`excluir_item` → `apagar_parcelado`); excluir o parcelado em Parcelados também tira as compras dele das faturas (`apagar_parcelado`). Com fatura paga, ambos são bloqueados. A parte de terceiro de compra dividida muda pela fatura ou em Parcelados, sempre no parcelado inteiro (`editar_divisao`). O valor de cada compra vem do CSV e não muda aqui.
- **Remover compra à vista** grava a linha em `ImportacaoIgnorada` (total 0), para não voltar como nova numa reimportação.
- **Renomear pessoa** (`renomear_pessoa`) também atualiza `FaturaItem.pessoa` e recalcula as faturas afetadas (`renomear_pessoa_nas_faturas`). Sem isso, o próximo recálculo recriava o reembolso com o nome antigo.
- **Gráficos:** reembolso não entra em receitas. Nas categorias e pessoas, aparece como série própria "A receber" (laranja) no gráfico e no cartão (`charts.py`: `categoria_mensal`, `totais_grafico`). O resumo do período soma as mesmas barras. A opção "não soma no total" saiu da tela; a categoria `terceiro` antiga continua fora do total.
- **Testes:** `test_fatura_reembolso.py`, `test_correcoes_reembolso.py` (remoção, renomear, migração idempotente, parcelado editado pela fatura, bloqueio de terceiro → seu), `test_parcelados.py` (desconto só para cartão). A renderização das telas não tem teste automatizado: o projeto não usa `TestClient`.
- **Pendente:** capturas de tela (`docs/*.png`) e banco demo precisam ser refeitos depois desta versão. Antes de publicar, testar a migração com uma cópia do banco real.

## 4. Início e gráficos (regras vigentes)

- **Cards do topo:** Receitas, Despesas, Saldo, Já pago e A pagar, só do mês de referência.
- **Gráfico Receitas × despesas por mês:** mostra X meses antes e Y meses depois do mês de referência. Padrão 6 antes e 3 depois. Configurável em Configurações (antes de 1 a 24, depois de 0 a 12).
  - Meses depois do mês atual aparecem em cor mais clara (barras "futuro").
  - O mês atual tem contorno.
- **Parcelas por mês** (gráfico da tela Parcelados): soma só as parcelas a pagar. As parcelas a receber ficam de fora.
- **Decidido e removido:** somatório dos últimos N meses e projeção dos próximos 3 meses no Início. A tela mostra só o mês de referência (decisão do usuário em 19/11/2026).
- **Lançamentos do mês:** três seções recolhíveis, na ordem Receitas, Despesas e Terceiros. Receitas e Despesas abrem por padrão; Terceiros fica fechada. Cada uma mostra a quantidade e o total no título; as cores ficam nas linhas (verde, laranja, vermelha), não na borda da seção (`index.html`, macro `tabela_lanc`).

## 5. O que já está pronto e funcionando

- **Versão 2026.12.3 (publicada; pytest passou com 203 testes):** total da fatura opcional na importação (`total_do_csv`, em `importacao.py`); só "Pagamento recebido" é ignorado (`IGNORAR_RE` em `fatura_nubank.py`), e estorno não vira compra mas diminui o total; compra inteira de terceiro não grava categoria (`_categorias_da_linha`, `_criar_plano_da_compra`, `_gravar_compra`); a receber no padrão "Pessoa · data · descrição" (`_descricao` em `parcelados.py`; reembolso em `cartoes.py`); prévia sem a soma bruta do CSV; testes em `test_total_automatico.py`; CHANGELOG, DOCS e HANDOFF atualizados. Sem mudança de banco.
- **Versão 2026.12.2 (publicada):** regras de categoria (seção 2b); ícone de regras ao lado de cada categoria e página de edição própria; regras preenchem campos vazios na importação, inclusive em compras já cadastradas e já lançadas; docs e CHANGELOG atualizados; README com a linha de regras; versão em `config.yaml`, `web.py` e CHANGELOG.
- **Versão 2026.12.1 (publicada):** parcelado com parte de terceiro mostra só a sua parte em parcelas, valor por mês, saldo e somatório; a descrição traz a parcela cheia e o valor de terceiro; o desconto continua sobre a parcela cheia (`valor_total` nas linhas). Testes novos em `test_divisao.py`.
- **Versão 2026.12.0 (publicada):** cartão vira categoria, com a despesa da fatura nela (`tag_do_cartao`, backfill em `db.py`); seções Pessoas, Recorrentes e Categorias recolhidas; cores do Início só nas linhas; parcelado dividido editável em Parcelados e na fatura (`editar_divisao`); exclusão de parcelado pela fatura (`apagar_parcelado`); prévia ordenada por situação, com o desconto na mesma linha; a receber nos gráficos e cartões de categoria e pessoa, em laranja, e opção "não soma no total" removida; terceiro à mão com nome, mês e cartão ("Maria · fatura dez/2026 · Nubank José"); seções recolhidas em Parcelados, Recorrentes, Cartões e Início; comparação de pessoa sem diferenciar maiúsculas; changelog e DOCS atualizados. README sem mudança (lista de funcionalidades não mudou).
- **Versão 2026.11.2 (pronta para testes, ainda não publicada):** fatura de cartão com reembolso (seção 3b); edição de compras; campo Terceiros removido do Início; documentação de duplicados (`DOCS.md`, README); testes em `test_faturas.py`, `test_fatura_reembolso.py`, `test_correcoes_reembolso.py`, `test_cartoes.py` e `test_rotas.py`.
- **Versão 0.0.20** (mesclada na principal). Testes OK.
- **Versão 0.0.21 (publicada na `main` com tag `v0.0.21`; testes OK):**
  - Categorias automáticas de recorrente e de pessoa, com trava de nomes e renomeação propagada (`app/services/tags.py`, `recurring.py`, `edit.py`, `parcelados.py`).
  - Backfill de recorrentes antigas em `generate_all`.
  - Checagem de categorias em importação e parcelados (`routers/importacao.py`, `routers/parcelados.py`).
  - Configuração de meses do gráfico em Configurações (`settings.py`, `configuracoes.py`, `configuracoes.html`), gráfico com futuro e mês atual (`charts.py`, `index.html`, `lancamentos.py`).
  - Correção do "Parcelas por mês" para somar só planos a pagar.
  - Gráfico da categoria com a mesma regra do Início (meses antes e depois configurados, futuros mais claros, mês atual com contorno), e cabeçalho "Últimos N meses" com a mesma configuração (`routers/categorias.py`, `services/charts.py`, `templates/tag_detalhe.html`).
  - Teste de rotas com `POST /configuracoes/grafico` incluído (`tests/test_rotas.py`).
  - `config.yaml` (0.0.21), `CHANGELOG.md`, `DOCS.md` e `README.md` atualizados.
  - Atenção: cria a coluna `recurring_rule.tag_id` (migração automática).
- **Versão 2026.11.0 (nome FinHome, ícone e versão na tela):** nome, slug e títulos das telas trocados; ícone no topo e favicon (`_nav.html`, `_style.html`); versão em Configurações (`web.py`, `configuracoes.html`); menu reordenado (Início, Recorrentes, Parcelados, Investimentos, Categorias, Cartões, Configurações); espaço entre título e navegação de mês corrigido; `seed_demo.py` com cartões, pessoas a receber e recorrente pausada; scripts de demonstração funcionam sem `PYTHONPATH`.
- **Versão 0.0.22 (visual e mensagens):** telas padronizadas (`_style.html`, `_macros.html`, `_chart.html`); ações das listas em ícones; erros de cadastro e edição em banner nas telas; confirmações de sucesso; capitalização (pessoa e recorrente em minúsculas, categoria como digitada); nome de categoria conferido com `reservar_categoria` ao criar; `ValueError` de parcelados, pessoa e lançamentos tratado como banner (sem 500); `tags_com_id_by_tx` e as categorias do plano e da recorrência trazem `kind`.
- **Versão 2026.11.1 (publicada, tag `v2026.11.1`, testes OK):** desconto por antecipação (Parcelados e Configurações, `taxa_desconto`); pessoas com primeira letra de cada palavra maiúscula (`nome_proprio` em `util.py`, filtro `pessoa`); categorias e recorrentes em minúsculas; recorrente de cartão com ajuste de fim de semana em `generate_all` (`vencimento_fatura`); README atualizado; testes do desconto, do fim de semana e de `nome_proprio`.
- Início com receitas e despesas separadas, status, atrasados e gráfico.
- Parcelados (pagar e receber), com edição e exclusão.
- Importação da fatura do Nubank (CSV): prévia, reconhecimento de compras já cadastradas e ignoradas, reimportação no mês seguinte, mensagem de resultado após gravar.
- Cadastro de cartões com dia de pagamento (fim de semana vai para o próximo dia útil). Cartão com vínculos não pode ser excluído.
- Recorrentes com verificação mensal, valor variável, categorias e receitas antes das despesas.
- Categorias com relatório mensal e tipo pessoa.
- Aba Investimentos: caixinhas, tipos, histórico, variação e gráficos. Sem vínculo externo.
- Configurações: backup, importação (com limite de 50 MB e validação), vencimento padrão, gráfico do Início e apagar dados.
- Scripts de demonstração: `seed_demo.py`, `seed_investimentos.py` e os CSV `fatura_nov.csv` e `fatura_dez.csv`.

## 6. Falta fazer

11. **Refatoração** (análise feita em dezembro/2026): primeiro testes de fumaça das telas (GET em todas e os POSTs principais); depois remover o código sem uso (`quitar_uma_parcela`, `set_third_party`, `_pessoa_da_tx`) e unir a leitura do CSV em `fatura_nubank.py`; depois dividir `importacao.py`, `cartoes.py` e `parcelados.py`; por último o frontend (JavaScript inline e macros). Cada etapa em commit separado.
12. **Lançamentos a receber antigos** mantêm o nome antigo. Regerar se quiser o padrão "Pessoa · data · descrição" neles.

Ordem sugerida. Itens com (usuário) dependem de decisão ou ação sua.

0. **Próxima versão:** prévia de notificações do Nubank por webhook. Desenho na seção 6a; código ainda não iniciado.
1. ~~**Mensagem de categoria em parcelados**~~ feito na 0.0.22 (a mensagem real vem do servidor).
2. ~~**Hiperlink da recorrente** no Início~~ já existia (`cat_pill` em `_macros.html`), conferido na 2026.11.1. Em Recorrentes, ainda não conferido.
3. **Tela de evolução mensal da recorrente:** ver salário, luz, gás ao longo dos meses (todos os meses ou um período).
4. **Compra parcelada como filtro:** o tipo "compra" com categoria própria, para filtrar uma compra parcelada como já se faz com pessoa.
5. ~~**Selo "recorrente"**~~ já existe em `tag_detalhe.html` (conferido na 2026.11.1).
6. **Liberar nome de recorrente excluída** quando a categoria antiga não tiver lançamentos (hoje fica bloqueado).
7. ~~**Fatura do cartão como total mensal**~~ feito na 2026.11.2 (seção 3b). Pendente: desfazer a fatura não reverte as parcelas, por decisão.
8. **Filtros livres de categoria** (não coberto).
9. **Testes automatizados** do fluxo novo: sugerido `test_categorias_recorrente.py` e testes de `charts.py` para `antes`/`depois` e futuro/atual.
10. **Itens antigos da 0.0.20:**
   - `charts.py` já foi conferido nesta rodada (ver seção 5).
   - `editar_parcelado.html` (não recebido): confirmar que mostra "A receber" e não "Cartão".
   - Faixas verde e vermelha em parcelados usam cores inline. Conferir visualmente.
   - Validar a conversão de parcelado em a receber com uma fatura de teste antes de usar na real (ela apaga parcelas pendentes do cartão).
   - Planos a receber criados antes da categoria automática não têm a categoria da pessoa. Ajuste único, se quiser.
   - ~~`tag_detalhe.html` usa `capitalize`~~ Resolvido na 2026.11.1: pessoa com `nome_proprio`; categoria e recorrente em `lower`.
   - Renomear uma pessoa em Categorias já atualiza `installment_plan.pessoa` (feito nesta rodada).
   - Dia de recebimento padrão: hoje é o dia da fatura. Decidir se passa a usar o padrão de Configurações.
   - ~~Recorrentes de cartão não aplicam o ajuste de fim de semana.~~ Resolvido na 2026.11.1.
   - Recorrentes já cadastradas com cartão mantêm o dia antigo até serem editadas. Lançamentos já gerados também mantêm a data antiga.
   - Lacunas de teste: não há testes HTTP para os POSTs de cartões, importação e investimentos. Não há teste para `soma_categoria_periodo`.

## 6a. Próxima versão: prévia de notificações do Nubank (webhook)

Status: desenho conversado e acertado com o usuário, sem código. Próximo passo: o plano completo (tabelas, rotas, telas e testes) para revisão antes de escrever código.

**Objetivo:** estimar quanto foi gasto no cartão no ciclo atual, a partir das notificações de compra no crédito que chegam ao iPhone. É uma área separada do resto do app.

**Isolamento (decidido):**
- não gera lançamento, fatura, parcelado, categoria nem investimento;
- não se relaciona com o CSV da fatura, nem é reconciliada com ele (o CSV continua sendo a fonte oficial);
- lê só os dados dos cartões cadastrados: nome, dia de fechamento e finais.

**Formato da notificação (exemplo real):** título "Compra no crédito aprovada"; corpo "Compra de R$ 84,24 APROVADA em ALMEIDA MERCADOS para o cartão com final 6649." O usuário ainda vai mandar outros formatos (estorno, recusa). Até lá, só este é tratado. Estorno não é tratado nesta versão.

**Captura:**
- Atalho do iOS com a automação "Quando uma notificação chegar", que faz `POST` para um endpoint do FinHome.
- O celular está na Tailscale, e o acesso é pela Tailscale.
- Autenticação: token aleatório de 32 bytes ou mais, no cabeçalho, obrigatório. O app não tem login. Botão "gerar novo token" nas configurações.

**Riscos registrados:**
- o token fica salvo no atalho. Se o Atalhos permitir exigir Face ID ou senha para executar, ativar;
- o cabeçalho nunca vai para log;
- o endpoint não responde dado sensível a quem não tem o token;
- se o acesso um dia sair da Tailscale (ex.: Nabu Casa), subir a proteção, com limite de tentativas por IP.

**Modelo:**
- `notificacao_pendente`: valor, estabelecimento, data e hora de recebimento (a data da compra é a da notificação, uma aproximação aceita pelo usuário), final, `cartao_id` (vazio = cartão não reconhecido). Sem status de conferência, porque não há gatilho de conferência.
- `cartao_final`: final, `cartao_id`, rótulo opcional e `ativo` (desativar sem apagar). Um final pertence a um só cartão. Cadastrado na aba Cartões, em "Finais de cartão". Um cartão pode ter vários finais (adicional, renovação).

**Regras de ciclo (decididas):**
- o corte é só a data de fechamento cadastrada no cartão. Sem heurística de horas e sem marcação de "perto do fechamento";
- a compra pertence ao ciclo que contém a data da notificação: do dia seguinte ao fechamento anterior até o próprio fechamento, inclusive;
- fechamento no dia 31 em mês curto usa o último dia do mês, como na fatura;
- cartão sem fechamento cadastrado não entra (a tela de Cartões já exige o fechamento);
- ciclo fechado não é apagado nem movido: fica no histórico, só com o total notificado. Sem comparação com o total da fatura (decidido).

**Tela "Prévia do mês" (nome ainda não decidido):**
- um bloco por cartão, com o ciclo atual (período, total, quantidade e lista com data e hora) e os ciclos fechados (total e lista);
- bloco separado "Cartão não reconhecido", com o final visível, até o final ser vinculado.

**Pendências antes do plano:**
1. nome da tela;
2. quantos ciclos fechados mostrar por padrão (sugerido: 6, com "ver mais");
3. formatos de notificação de estorno e recusa, quando o usuário mandar.

## 7. Aguardando decisão do usuário

Sugestões feitas durante a conversa e ainda não escolhidas. Não implementar sem confirmação.

- **Total em aberto por pessoa** na tela da categoria (todos os meses, não só o mês em exibição).
- **Botão "quitar tudo"** para uma pessoa: marca as parcelas pendentes como recebidas.
- **Cobranças em atraso a receber:** hoje receita nunca fica atrasada, por decisão anterior. Pode valer contar as parcelas vencidas e não recebidas.

## 8. Deixado para depois

Combinado com o usuário: não fazer agora.

- **Recusadas:** patrimônio no Início (saldo mais caixinhas); meta por caixinha com barra de progresso.
- **Adiado:** avisos no Home Assistant.
- **Segurança (baixa prioridade):**
  - `panel_admin: false` em `config.yaml`. Se houver contas de convidados, mudar para `true`.
  - Sem CSRF nos formulários. Exige token em todos os formulários.
  - Dependências sem versão fixa e Chart.js sem SRI. Fixar versões em `requirements.txt` e adicionar `integrity` ao Chart.js.
  - Dados e backups em texto puro (informativo).
- **Capturas de tela (docs/*.png):** script pronto em `financas/scripts/capturar_telas.py` (desktop, Playwright, Chart.js local). As imagens são geradas na máquina do usuário, porque o assistente não tem FastAPI/SQLModel nem acesso à internet para rodar o app.
- **Nome e ícone do app:** não escolhidos. Sugestões: Lar Financeiro, Homeledger, Cofre Local. Ícone preferido: casa com barras (estilo HA).
- **Chart.js:** manter o CDN (o app só roda com internet no HA).

## 9. Método de trabalho

- Commit, push e tag: o assistente não tem acesso ao GitHub nesta conta. Quem faz é o usuário, no repositório local, direto na `main` (sem branch). Procedimento completo na seção 10.

- O assistente não acessa o disco do usuário nem o repositório. Por isso:
  - O usuário envia os arquivos **reais** do repositório, não o repomix (que remove comentários e pode trazer linhas repetidas por artefato).
  - O assistente aplica as alterações em cópias, por script com verificação de cada trecho, e devolve um zip com a estrutura `financas/...` contendo só os arquivos alterados. Versões do zip: v3 (routers), v4 e v5 (gráfico).
  - Arquivos apagados não vão no zip: são listados para o usuário apagar à mão.
- Para mudanças de frontend, preferir arquivos completos no zip. Trechos só quando forem poucos e claros.
- Ao reescrever um template, o assistente precisa do original. Não reescrever às cegas.
- Ao editar vários trechos de um mesmo arquivo em scripts, ler o arquivo de novo a cada substituição.
- Sem código longo em respostas de discussão.
- Commit e push só quando o usuário pedir. Trailer do commit: `Co-Authored-By: Claude Haiku 5.5 <noreply@anthropic.com>`, sem `Claude-Session` (regra definida pelo usuário neste HANDOFF).
- Conversa em português do Brasil.
- Ambiente sem instalação de pacotes: testes não podem ser rodados pelo assistente. Quem roda é o usuário.

## 10. Procedimento para subir uma nova versão

Sempre que o usuário pedir para subir uma nova versão, o assistente faz tudo abaixo, na ordem:

1. **Confirmar o número da versão** com o usuário. Padrão desde 2026.11.0: `ano.mês.número` (ex.: 2026.11.1 para a segunda entrega de novembro; 2026.12.0 para a primeira de dezembro). Não voltar para `0.0.x` ou `1.x`: o Home Assistant trata uma versão menor como downgrade e não oferece a atualização.
2. **Pedir os arquivos reais** que vão mudar: `financas/config.yaml`, `financas/CHANGELOG.md`, `financas/README.md` (se mudar algo visível ao usuário), `financas/DOCS.md` (se mudar uso), e os arquivos de código alterados. Não usar repomix como base.
3. **Atualizar `config.yaml`:** campo `version` com o número novo.
4. **Atualizar `CHANGELOG.md`:** nova seção no topo, com número, data (dd/mm/aaaa) e lista curta do que mudou, em português, sem detalhes internos.
5. **Atualizar `README.md`** (reduzido) e `DOCS.md` só se o que o usuário vê ou faz mudou.
6. **Atualizar este HANDOFF:** mover os itens feitos da seção 5 para a versão nova, marcar a seção 6 e atualizar a data no topo.
7. **Gerar o zip** com todos os arquivos alterados (incluindo `config.yaml`, `CHANGELOG.md`, `README.md`, `DOCS.md` e `HANDOFF.md`), na estrutura `financas/...`, e enviar ao usuário.
8. **Testes:** o usuário roda `uv run pytest -v`. Só seguir para o commit se passarem.
9. **Commit, push e tag na `main`** (sem branch), feitos pelo usuário no computador:

```bash
git checkout main
git pull
git add financas/
git status            # confira a lista antes de commitar
git commit -m "Título curto (versão)

- item do que mudou
- item do que mudou

Co-Authored-By: Claude Haiku 5.5 <noreply@anthropic.com>"
git push origin main
git tag vX.Y.Z
git push origin vX.Y.Z
```

Regras do commit: mensagem com título e lista de mudanças, trailer `Co-Authored-By: Claude Haiku 5.5 <noreply@anthropic.com>`, sem `Claude-Session`. Se `git status` mostrar arquivos fora da lista da versão, parar e conferir antes de commitar.

O assistente não tem acesso ao GitHub nesta conta: não tenta commit, push ou tag. Entrega o zip e os comandos.

## 11. Como continuar

Peça ao novo chat para ler este HANDOFF. Para os itens da seção 6, pergunte ao usuário quais quer aplicar e peça os arquivos reais correspondentes. Não use o repomix como base.
