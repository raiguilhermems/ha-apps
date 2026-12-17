# Changelog

## 2026.12.4 — 16/12/2026

- Importação: a fatura do Nubank agora é lida pelo **arquivo OFX**, não mais pelo CSV. O CSV foi retirado.
- Importação: o total da fatura, em branco, vem do saldo do próprio arquivo (BALAMT). Se você digitar outro, ele vale.
- Importação: o total da fatura, o valor de terceiro à mão e quem pagou saíram da tela de envio e ficaram na prévia. O total vem preenchido com o saldo do arquivo (BALAMT) e pode ser editado ali; o aviso de diferença atualiza ao digitar.
- Importação: o desconto de antecipação é ligado à compra pelo identificador do OFX (FITID), então funciona mesmo com duas compras de nome igual na mesma fatura.
- Importação: compras iguais, com identificadores diferentes, viram planos separados. Planos antigos (importados por CSV) continuam sendo reconhecidos pelo nome.
- Prévia: a diferença entre a soma das compras e o total só aparece acima de 1 centavo (o banco arredonda).
- Dependências fixadas em versões exatas (requirements.txt e requirements-dev.txt).
- Chart.js carregado com verificação de integridade (SRI).
- Início: os nomes de reembolsos e parcelas a receber saem sem a data repetida ("Pessoa · descrição"); a coluna de vencimento já mostra a data. A fatura continua com o mês ("Pessoa · fatura dez/2026 · Cartão").
- Início: as tabelas de Receitas, Despesas e Terceiros têm as mesmas larguras de coluna, então ficam alinhadas.
- Menu: passou de barra no topo para menu lateral, com as páginas em grupos. Ele pode ser ocultado com o botão «; o estado fica salvo no navegador. No celular, o menu abre por cima da tela.
- Menu: a versão aparece no rodapé do menu lateral.
- Documentação: README, HANDOFF e DOCS atualizados. O HANDOFF traz o plano da próxima versão: separar a prévia da fatura por final de cartão, com as notificações de compra do iPhone recebidas por webhook.
- Meses: a navegação ficou num bloco único, com setas, o mês por extenso ("Dezembro 2026") e botão para voltar ao mês atual. É a mesma em todas as telas que têm mês.

## 2026.12.3 — 15/12/2026

- Importação: o total da fatura é opcional. Em branco, o app soma as compras e desconta estornos e descontos de antecipação. Se você digitar o total, ele vale, e a prévia avisa se a soma do CSV for diferente.
- Importação: só "Pagamento recebido" é ignorado. Estornos diminuem o total da fatura.
- Importação: compra inteira de terceiro não leva categoria, nem as das regras.
- Prévia: a linha de totais mostra o total, os descontos por antecipação e os estornos.
- Lançamentos a receber no padrão "Pessoa · data · descrição". Vale para os lançamentos novos; os já criados mantêm o nome antigo.

## 2026.12.2 — 06/12/2026

- Categorias: **regras de categoria**. Cada regra procura um texto no nome da compra (contém, começa com ou termina com) e preenche as categorias. Um ícone ao lado de cada categoria abre as regras dela; o link **Regras de categoria** mostra todas.
- Categorias: na tela de regras, um teste de nome mostra quais regras casam antes de salvar. Pausar, editar e excluir regras.
- Importação: as regras preenchem só campos vazios, em compras novas, parcelas de compras já cadastradas e compras à vista já lançadas. Categoria já preenchida não muda.
- Categorias: renomear uma categoria atualiza as regras; excluir uma categoria tira o nome delas, e regra que fica sem categoria é excluída.

## 2026.12.1 — 03/12/2026

- Parcelado com parte de terceiro: parcelas, valor por mês, saldo e somatório "Saldo a pagar" mostram só a sua parte, inclusive o valor de cada linha; a descrição mostra a parcela cheia e o valor de terceiro. O desconto por antecipação continua sobre a parcela cheia.

## 2026.12.0 — 03/12/2026

- Parcelados: a parte de terceiro de uma compra dividida pode ser editada em **Parcelados** e em **Editar fatura**. A mudança vale para o parcelado inteiro.
- Cartões: remover um parcelado na edição da fatura apaga o parcelado inteiro, incluindo a parte de terceiro. Excluir um parcelado em Parcelados também tira as compras dele das faturas. Fatura paga recusa a exclusão.
- Cartões: o terceiro lançado à mão aparece como "Nome - fatura mês - cartão", por exemplo "Maria · fatura dez/2026 · Nubank José". O mesmo nome vai para o reembolso no Início.
- Cartões: as seções de cada fatura (Vencimento, Parcelada, Adiantada e Terceiros) ficam recolhidas, no mesmo estilo de Parcelados.
- Prévia da importação: as linhas são ordenadas por situação (nova, cadastrada, paga, lançada e ignorada) e depois pela data. O desconto fica na mesma linha da situação.
- Categorias e pessoas: o a receber aparece no gráfico e no cartão **A receber**, em laranja. O resumo do período soma exatamente as barras que o gráfico mostra.
- Categorias e pessoas: a tabela de lançamentos mostra o a receber como "A receber", em laranja, e não como receita.
- Categorias: a opção **Não soma no total** saiu. Categorias antigas que a tinham marcada passam a contar no total. A categoria terceiro antiga continua fora do total.
- Parcelados: **A receber**, **A pagar** e **Concluídos** ficam recolhidos. Concluídos reúne os parcelamentos já quitados.
- Cartões viram categorias: cada cartão tem uma categoria com o nome dele. A despesa de cada fatura entra nela, então a tela da categoria mostra quanto o cartão custou em cada mês. Cartões antigos ganham a categoria na primeira abertura do app.
- Cartões: a categoria de um cartão aparece como "cartão", com o nome como foi cadastrado. Na tela de Cartões, um ícone ao lado da situação da fatura leva ao detalhamento.
- Categorias: as seções Pessoas, Recorrentes e Categorias ficam recolhidas. Os cartões aparecem numa seção própria, Cartões, separada das categorias.
- Início: os lançamentos do mês ficam em três seções recolhíveis, na ordem Receitas, Despesas e Terceiros. Receitas e Despesas abrem por padrão; Terceiros fica fechada. Cada linha tem a cor do seu tipo: verde, laranja ou vermelho.
- Recorrentes: **Regras** fica recolhida, logo acima de **Verificação do mês**.
- Correção: ao comparar uma compra da prévia com a já lançada, o nome de quem paga não diferencia maiúsculas. Antes, uma compra dividida podia pedir para mudar em Parcelados sem ter mudado nada.
- Atenção: ao abrir esta versão, cada cartão ganha uma categoria com o nome dele, e as despesas das faturas antigas entram nela. A migração é automática e pode rodar mais de uma vez sem efeito extra.

## 2026.11.2 — 27/11/2026

- Cartões: cada cartão tem vencimento e fechamento da fatura. A tela mostra se a fatura está em aberto ou fechada.
- Cartões: você digita o **total da fatura**. O total não vem do CSV.
- Cartões: a despesa da fatura no Início é a sua parte: total menos o que é de terceiro. O líquido fica guardado na fatura para o histórico.
- Terceiros da fatura: cada pessoa que vai devolver vira um **reembolso (a receber)** no vencimento da fatura. Reembolso não conta como receita.
- Ao marcar a fatura como paga (em Cartões ou no Início), as parcelas e recorrências do cartão daquele mês são marcadas como pagas.
- Importação da fatura: a prévia tem duas seções. **Parcelados**, como antes. **Compras à vista**, que ficam registradas na fatura para conferência, com destino "sua" ou "de outra pessoa". Compras de terceiro geram reembolso no vencimento.
- Importação: campo obrigatório **Total da fatura**. A prévia avisa se a soma do CSV difere do total, mas não impede a gravação.
- Importação: as compras à vista já lançadas ou ignoradas antes não voltam como novas.
- Início: o campo Terceiros saiu do formulário e das linhas. Lançamentos antigos continuam no banco, sem aparecer nem descontar.
- Lançamentos da fatura e reembolsos são editados e excluídos pela tela Cartões.
- Parcelados: botão **Quitar tudo** em cada parcelamento. Marca como pagas (ou recebidas) as parcelas que faltam, sem esperar o vencimento. Útil quando você já adiantou o restante.
- Parcelado de terceiro (a receber): cada parcela continua sendo um reembolso no mês de recebimento, e não conta como receita.
- Cartões: edição da fatura sem excluir e importar de novo. Em cada compra à vista ou à mão você muda o nome, quem paga (sua ou de terceiro) e as categorias, ou remove a compra da fatura. O Início é recalculado.
- Cartões: a tela começa pelas faturas do mês. O cadastro de cartões fica em **Gerenciar cartões**, recolhido.
- Reembolsos aparecem como "Sergio · Fatura Nubank · nov/2026". O link na lista do Início ficou curto.
- Parcelados: botão **Quitar**. Recorrentes: categorias e valor variável cabem na mesma linha.
- Correção: o desconto por antecipação não considera mais a parcela que já está na fatura aberta do cartão. Usa a data de fechamento da fatura.
- Cartões: a tela mostra só a sua parte no Início. Total, valor à mão e quem pagou ficam em **Editar fatura**, que grava tudo junto.
- Cartões: o parágrafo de reembolsos saiu da tela. Os reembolsos estão no Início.
- Início: reembolsos têm um grupo próprio, em laranja, entre Receitas e Despesas, com o total "A receber (terceiros)" no resumo. Não somam em Receitas.
- Reembolso aparece em laranja, com a etiqueta "a receber", no Início e em Cartões. Não conta como receita, nem no saldo nem no gráfico por categoria.
- Cartões: a coluna de terceiro mostra só o nome de quem paga. A coluna Destino saiu: nome preenchido = de terceiro; em branco = sua.
- Correção: renomear uma pessoa atualiza as compras da fatura e os reembolsos. Antes, a próxima gravação recriava o reembolso com o nome antigo.
- Correção: remover uma compra à vista da fatura registra o histórico. Importar o mesmo CSV de novo não a traz de volta como nova.
- Documentação: nova seção **Como evitar duplicados**, com a regra de cada campo.
- Cartões: compras parceladas também se editam em **Editar fatura**. Nome, categorias e de quem é (terceiro) mudam no plano e nas parcelas pendentes, em Parcelados. Parcelado de terceiro não volta a ser seu por essa tela.
- Cartões: rótulos de tipo **importada**, **parcelada** e **manual**. A coluna Valor fica por último nas duas seções.
- Laranja para "de terceiros" em todas as telas, inclusive Parcelados, para manter o padrão do app.
- Parcelados: desconto por antecipação só para compras no cartão. Boleto, carnê e demais não mostram desconto.
- Atenção: esta versão cria a coluna `account.dia_fechamento`, a tabela `fatura_cartao`, a tabela `fatura_item` e as colunas `transacao.reembolso`, `transacao.fatura_id` e `fatura_cartao.liquido_cents`. A migração é automática.
- Atenção: a migração converte dados antigos. Parcelas a receber e a receita "pago por terceiro" de faturas antigas viram reembolso e saem das receitas do mês. Por isso o saldo de meses com terceiros antigos pode mudar, e passa a ficar certo.

## 2026.11.1 — 23/11/2026

- Parcelados: cada compra a pagar mostra o desconto estimado para quitar de uma vez as parcelas futuras. A parcela do mês atual não entra, porque já está em aberto.
- Configurações: nova seção **Desconto por antecipação**, com a taxa anual usada no cálculo (padrão 10,58% ao ano, efetiva).
- Pessoas aparecem com a primeira letra maiúscula. Categorias e recorrentes aparecem em minúsculas.
- Recorrentes de cartão: se o dia de pagamento cair em fim de semana, o lançamento passa para o próximo dia útil, como na fatura. Lançamentos já criados mantêm a data antiga.

## 2026.11.0 — 21/11/2026

- Novo nome: **FinHome**, com ícone próprio na loja de add-ons, na barra lateral e no topo de cada tela.
- Versionamento por data (ano.mês.número). A versão atual aparece na tela de Configurações.
- Atenção: o identificador do add-on mudou para `finhome`. Instale como um app novo. Antes de desinstalar a versão anterior, baixe o backup em Configurações, e depois importe-o no FinHome.

## 0.0.22 — 21/11/2026

- Telas padronizadas: títulos, navegação de mês, cores, botões e nomes de status iguais em todas as telas.
- Ações das listas com ícones do mesmo tamanho: marcar pago ou recebido, desfazer, pausar ou ativar, editar, excluir e atualizar. Ao passar o mouse, aparece o nome da ação.
- Erros de cadastro e de edição aparecem como aviso na própria tela, em vez de mensagem técnica.
- Confirmação ao criar, salvar ou excluir categorias, recorrentes, cartões e configurações.
- Pessoas e recorrentes aparecem em minúsculas. Categorias mantêm o nome como foi digitado.
- Não é mais possível criar uma categoria com o nome de uma pessoa ou recorrente já existente. O app avisa e não grava nada.
- Investimentos: lista mais compacta, com o botão Editar.
- Parcelados: a mensagem de categoria repetida agora mostra o motivo.

## 0.0.21

- Recorrentes viram categorias automaticamente, com link para ver a evolução mês a mês. Renomear a recorrente renomeia a categoria.
- Pessoas e recorrentes não podem ter o nome de outra categoria. Lançamentos digitados à mão e a importação da fatura também são conferidos.
- Renomear uma pessoa atualiza os planos a receber e os lançamentos pendentes.
- Excluir uma recorrente mantém a categoria dela no histórico, como categoria comum.
- Configurações: quantidade de meses antes e depois do mês de referência no gráfico (padrão 6 e 3). Vale para o Início e para as categorias.
- Gráficos: meses ainda não fechados aparecem em cor mais clara, e o mês atual tem contorno.
- Categorias: o rótulo de resumo segue a mesma configuração de meses.
- Parcelas por mês: soma só as parcelas a pagar; as parcelas a receber ficam de fora.
- Atenção: esta versão cria a coluna `recurring_rule.tag_id`. A migração é automática; não precisa recriar o banco.

## 0.0.20

- Parcelados: nova seção **A receber** para compras feitas no cartão para outra pessoa, que vai devolver o valor. Cada parcela recebida entra como receita no mês do recebimento, sem conta de cartão.
- Importação da fatura: a prévia tem a opção "de outra pessoa", com o nome de quem paga. Essas compras viram a receber, e não parcelado. Se alguma estiver sem nome, nada é gravado.
- Reimportar a fatura não duplica as compras de terceiros já cadastradas.
- Prévia: "de outra pessoa" aparece em todas as linhas. Marcar em uma compra já cadastrada converte o parcelado em a receber; em uma ignorada, cadastra como a receber.
- Categorias: a edição permite mudar o tipo entre categoria e pessoa. A tela de cada categoria mostra o selo do tipo.
- A receber: o nome da pessoa aparece só uma vez, como link.
- Categorias têm tipo: "categoria" ou "pessoa". Pessoas aparecem em uma lista própria na tela de Categorias.
- A prévia da importação sugere as pessoas já cadastradas (campo com sugestões).
- A receber: o nome da pessoa leva à categoria dela.
- A receber: o nome de quem paga vira categoria automaticamente nas parcelas. Na tela de Categorias, a pessoa mostra tudo que ela deve e já pagou. Editar o plano não remove essa categoria.
- Parcelados: os cards de saldo passam a ser "Saldo a pagar" e "Saldo a receber".
- Atenção: esta versão cria as colunas `installment_plan.tipo`, `pessoa`, `parcela_inicial` e `cartao_origem_id`. A migração é automática; não precisa recriar o banco.

## 0.0.19

- Segurança: o nome do cartão não entra mais no código JavaScript da confirmação de exclusão.
- Segurança: a importação de backup aceita arquivos de até 50 MB, confere se o arquivo é um banco deste app antes de substituir os dados e lê o arquivo por partes.
- Segurança: o caminho do ingress do Home Assistant é validado antes de ser usado em redirecionamentos.
- README reduzido e reorganizado.
- Novos testes para o prefixo do ingress e para a validação do backup.
- Sem mudança na estrutura do banco.

## 0.0.18

- Início: removida a projeção dos próximos meses.
- Configurações: removida a seção Projeção, que só controlava o horizonte da projeção.
- Botões com tamanho único em todas as telas. Ações em linha única nas tabelas.
- Parcelados e importação da fatura: rótulos "Mês ano da parcela atual" e "Mês ano da fatura".
- Recorrentes: receitas listadas antes das despesas, na tabela de regras e na verificação do mês.
- Recorrentes de cartão usam o dia de pagamento cadastrado no cartão, em vez do dia escolhido no formulário.
- Recorrentes: valor variável centralizado verticalmente.
- Categorias: rótulo acima do gráfico com a soma de receitas e despesas dos últimos 6 meses, até o mês em exibição.
- Investimentos: nome da caixinha sem quebra de linha; campo de valor atualizado e data mais compactos.
- Código: removidos imports e chaves duplicadas em categorias e no início.
- Sem mudança na estrutura do banco.

## 0.0.17

- Nova aba Investimentos: caixinhas com nome, tipo e valor atual, histórico de atualizações, gráfico de evolução do total e de cada caixinha. Sem vínculo com instituições.
- Parcelados mostra o resultado da importação da fatura (compras criadas e atualizadas).
- Script `scripts/seed_investimentos.py` gera caixinhas fictícias no banco demo.
- Tabelas: cabeçalhos centralizados em todas as telas; valores centralizados, exceto a coluna Descrição, que fica à esquerda.
- Início: removidas as cores verde e vermelha do texto da coluna Valor. As bordas coloridas à esquerda permanecem. Status com primeira letra maiúscula.
- Recorrentes: faixa colorida à esquerda das linhas (verde para receita, vermelho para despesa), igual ao Início.
- Botões de ações padronizados e espaçados igualmente em Início, Recorrentes e Categorias.
- Categorias: os três botões de ações ficam em uma única coluna, na mesma linha.
- Cartões: campo de dia de pagamento menor, com o botão Cadastrar na mesma linha.


## 0.0.16

- Nova aba Investimentos: caixinhas com nome, tipo e valor atual, histórico de atualizações, gráfico de evolução do total e de cada caixinha. Sem vínculo com instituições.
- Parcelados mostra o resultado da importação da fatura (compras criadas e atualizadas).
- README com o roteiro do banco demonstração e dos arquivos de fatura de teste.
- Script `scripts/seed_investimentos.py` gera caixinhas fictícias no banco demo.
## 0.0.15

- Importação da fatura do Nubank (CSV) na aba Parcelados, com prévia antes de gravar.
- Prévia marca compras já cadastradas e compras ignoradas em importações anteriores.
- Reimportar no mês seguinte não duplica as parcelas já cadastradas.
- Nova aba Cartões: cadastro com nome e dia de pagamento da fatura (fim de semana passa para o próximo dia útil).
- Parcelados e Recorrentes escolhem o cartão numa lista de cartões cadastrados.
- Mês da fatura escolhido em lista de mês e ano, já preenchido com o mês atual.
- Atenção: esta versão cria as colunas `account.dia_pagamento` e `installment_plan.origem_csv` e a tabela `importacao_ignorada`. Em instalações com dados antigos, apague o banco ou reinstale o add-on.
## 0.0.14

- Celular: a barra de abas ficou numa faixa só, com rolagem horizontal.
- Celular: o cabeçalho de cada grupo (Receitas e Despesas) e o nome do lançamento ficam em linha única.
- README atualizado, com descrição de cada tela e capturas novas.
- Script `scripts/seed_demo.py` para gerar um banco de demonstração com dados fictícios (uso de desenvolvimento).

## 0.0.13

- Início: lançamentos separados em receitas e despesas, com cabeçalho e total de cada grupo. Receitas em verde e despesas em vermelho.
- Início: as categorias de cada lançamento são links para a tela da categoria.
- Categorias: gráfico mensal de receitas e despesas da categoria, que acompanha o mês selecionado.
- Categorias: despesas em vermelho, no card e na tabela de lançamentos.
- Novo teste para o gráfico mensal da categoria.

## 0.0.12

- Removido o código de faturas que não era mais usado (modelos `Invoice` e `Valuation` e campos `invoice_id`, `purchase_date` e `is_recurring`).
- A projeção passa a identificar recorrentes pela regra de origem, sem mudar os valores exibidos.
- Mensagens de erro de categorias usam o nome "categoria".
- Novo teste para garantir que recorrentes entram na projeção como compromisso.
- **Atenção:** esta versão muda a estrutura do banco. Em instalações com dados, é preciso recriar o banco (desinstalar e instalar de novo o app, após baixar o backup).

## 0.0.11

- Código reorganizado em módulos por tela (`app/routers/`). Nenhuma tela ou URL mudou.
- Removido código legado de faturas e dívidas que não era mais usado.
- Adicionados testes automatizados (pytest) para cálculos, recorrentes, parcelados e rotas.

## 0.0.10
- Categorias aparecem como caixinhas clicáveis em Recorrentes e Parcelados, e abrem o detalhamento da categoria.
- Cartão aparece como caixinha na lista de recorrentes, no mesmo estilo do valor das parcelas.

## 0.0.9
- Parcelados podem ser editados: descrição, valor da parcela, dia do vencimento e categorias. As alterações valem para as parcelas pendentes; as pagas não mudam.
- Botão Editar na lista de parcelados.
- Formulários de parcelados passam a respeitar o endereço do Home Assistant.

## 0.0.8
- Recorrentes e parcelados aceitam categorias. Os lançamentos gerados já saem com elas.
- Editar uma recorrência atualiza as categorias dos lançamentos pendentes.
- Cadastro de parcelado com erro (por exemplo, cartão sem nome) mostra um aviso na tela, em vez de texto cru.

## 0.0.7
- Categorias: botão Editar em vez de salvar direto na lista, e página de edição própria.
- Configurações: vencimento padrão, com opção de 1º dia útil (segunda a sexta, sem feriados).
- Recorrentes e parcelados: campo de vencimento com lista de dias e 1º dia útil.
- Início: saldo verde quando positivo e vermelho quando negativo.
- Checkbox "Não soma no total" e "Valor variável" alinhados ao texto.
- Títulos "Ações" nas colunas de botões, e títulos e valores centralizados nas tabelas.
- Configurações: erros de confirmação e de arquivo voltam para a tela com aviso, em vez de mostrar texto cru.
- Links das telas de categoria passam a respeitar o endereço do Home Assistant.

## 0.0.6
- Ajuste visual para celular: campos de data e mês com largura correta, botões das tabelas na mesma linha e valores em R$ sem quebrar a linha.

## 0.0.5
- Textos das telas de categorias revisados: a palavra "tag" saiu de todas as telas.

## 0.0.4
- Tags renomeadas para Categorias nas telas. O endereço agora é /categorias, e o antigo /tags redireciona.

## 0.0.3
- Nova aba Configurações: projeção de 1 a 12 meses, backup (baixar e importar) e apagar dados com confirmação.

## 0.0.2
- Layout adaptado para celular: menu em duas linhas, tabelas com rolagem horizontal e cartões em duas colunas.

## 0.0.1
- Primeira versão no Home Assistant: lançamentos, recorrentes, parcelados, tags, projeção e gráficos.
