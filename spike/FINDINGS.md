# Achados do spike

**Hipótese:** um agente OpenCode headless, dentro de um container, leva um item de roadmap de `/opsx:propose` até `/opsx:apply` pela API HTTP, sem uma pessoa no terminal, de forma confiável.

**Resultado:** confirmada para o caso testado. Foram **4 de 4 execuções reais bem-sucedidas** (1 avulsa e 3 repetidas), sem perguntas, sem retomadas e sem erros, com custo médio de **US$ 0,016** e cerca de **104 s** por execução. O código gerado estava correto e com testes.

A **Q3**, testada à parte com um item ambíguo, mostrou que o agente usa a ferramenta de pergunta, com perguntas agrupadas e opções, mas **só quando a instrução manda esclarecer**. Com a instrução headless atual, ele decide sozinho e nem sempre marca essas decisões como suposição. Isso afeta diretamente o HITL da fábrica.

## Ambiente

| Item | Valor |
|---|---|
| OpenCode / OpenSpec | 1.19.5 / 1.15.0, dentro da imagem `orcspike-agent:0.1` |
| Gateway | LiteLLM v1.83.14-stable (fixado por digest) + Postgres 17 |
| Modelo | `deepseek/deepseek-v4.1-flash-1017` via OpenRouter, exposto como `factory-model` |
| Repositório-alvo | CLI de tarefas em Python (`fixtures/toy-repo`), 5 testes |
| Item | Comando `done <id>` (`fixtures/item.md`) |
| Execuções | `runs/run-20261122-195800-5de0` e `runs/batch-20261122-195952-8c3b-{1,2,3}` |

Todas as evidências citadas abaixo ficam em `spike/runs/`, que não é versionado. Sem a pasta, os números deste documento são o registro.

## Respostas

### Q1. Os comandos do OpenSpec aparecem em `GET /command` e podem ser disparados por `POST /session/{id}/command`?

**Sim.** Depois do `openspec init --tools opencode`, o servidor lista `opsx-propose`, `opsx-apply`, `opsx-explore`, `opsx-archive`, `opsx-sync` e `opsx-update`, além das skills como `openspec-*`. O comando recebe os argumentos e expande o texto da skill na sessão.

Detalhes que importam para o v0:

- `POST /session/{id}/command` é **síncrono**: só responde quando o agente termina, o que pode levar minutos. O driver o envia numa thread e decide o fim pelos eventos.
- Um comando inexistente dá HTTP 500 e `session.error`. O driver confere `GET /command` antes de enviar.
- Não foi preciso o plano B (enviar a instrução como prompt).

*Evidência:* `runs/evidence/q1-commands.json`, `tests/integration/test_driver_live.py`.

### Q2. Um agente headless leva um item de propose a apply sem humano? Em quantas de 3 execuções?

**Sim, em 3 de 3**, e também na execução avulsa.

| Execução | propose (ativo) | apply (ativo) | Ferramentas | Total | Custo |
|---|---|---|---|---|---|
| run-...-5de0 | 34 s | 44 s | 63 | 93 s | US$ 0,0141 |
| batch-1 | 38 s | 45 s | 45 | 98 s | US$ 0,0139 |
| batch-2 | 50 s | 59 s | 72 | 124 s | US$ 0,0205 |
| batch-3 | 48 s | 38 s | 49 | 101 s | US$ 0,0144 |

Em todas as execuções o agente criou a change com proposal, specs, design e tasks, ela passou no `openspec validate`, ele implementou e marcou todas as tarefas, e a suíte passou. A branch de cada execução tem um commit de propose e um de apply.

Na execução revisada, o código cobre os casos de borda pedidos (id inexistente falha sem alterar o arquivo; marcar de novo não muda nada), o agente acrescentou 4 testes, e o `design.md` traz uma seção de suposições registradas, como a instrução headless pedia.

*Evidência:* `runs/batch-20261122-195952-8c3b/summary.md`, `report.md` de cada execução, `runs/evidence/q2-q5-q8-runs.json`.

### Q3. Quando o agente tem uma dúvida, ele usa a ferramenta de pergunta ou escreve em texto e para?

**Usa a ferramenta, mas só quando é instruído a perguntar.** Com a instrução headless da fábrica, ele não pergunta nada, nem diante de um item ambíguo.

Nas 4 execuções do item claro não houve pergunta nenhuma. Para separar "não teve dúvida" de "não quis perguntar", uma sonda rodou só o propose de um item deliberadamente vago ("as tarefas precisam ter prioridade, e a lista deve mostrar isso de algum jeito"), em duas variantes, duas vezes cada:

| Variante | Instrução | Perguntas pela ferramenta | Perguntas em texto | Resultado |
|---|---|---|---|---|
| `fabrica` | "pergunte só se for bloqueante; use a ferramenta" | 0 em 2 | 0 | concluída: decidiu sozinho |
| `duvida` | "esclareça os requisitos ambíguos antes; use a ferramenta" | 2 em 2 | 0 | concluída depois da resposta |

O que se viu na variante `duvida`:

- Ele fez **uma única chamada** à ferramenta, com **5 ou 6 perguntas agrupadas**, cada uma com 2 a 4 opções: níveis de prioridade, valor padrão, sintaxe no `add`, exibição no `list`, ordenação e tarefas antigas sem prioridade.
- Numa das execuções, ele marcou a opção preferida de cada pergunta com "(Recommended)".
- Depois da resposta, entregue pela API na mesma sessão, ele seguiu e completou a change. O relógio de tempo ativo ficou parado durante a espera.
- **Nenhuma pergunta foi feita em texto solto.** O caso "escreve a pergunta e para" não apareceu.

O que se viu na variante `fabrica`: ele decidiu os níveis, o padrão e a exibição por conta própria, e **o registro dessas decisões como suposição foi irregular**:

- Numa execução, as escolhas centrais (rótulos `alta`/`media`/`baixa`, sem ordenação) aparecem marcadas como "Suposição registrada" no `design.md`.
- Na outra, as mesmas escolhas aparecem só como decisões de design, e a única "suposição" marcada é um detalhe periférico.

Também está estabelecido que a ferramenta de pergunta **só existe com `OPENCODE_ENABLE_QUESTION_TOOL=1`**. A imagem liga essa variável.

*Evidência:* `runs/evidence/q3-question-channel.json`, `runs/q3-*/events.jsonl`, `runs/q3-fabrica-*/workspace/openspec/changes/prioridade-nas-tarefas/design.md`, `probes/q3_question_channel.py`.

### Q4. A conferência por artefatos distingue "concluída" de "incompleta"?

**Sim, nos casos exercidos.**

- Com o modelo falso, que só responde "pong", a etapa de propose terminou ociosa sem change criada. A conferência a classificou como **incompleta**, mandou a instrução de continuar duas vezes e encerrou a execução como falha na etapa de propose.
- Com o modelo real, as 8 etapas foram classificadas como **concluídas** só depois de `openspec status`, `openspec validate`, o progresso das tarefas e o `pytest` confirmarem.
- Os casos negativos (artefato ausente, change inválida, tarefas pendentes, testes falhando) estão cobertos com workspaces preparados.

O que não foi observado: um agente real que **declara** ter terminado sem ter terminado. Nenhuma das execuções reais precisou de retomada.

*Evidência:* `tests/test_checks.py`, `tests/test_run.py`, relatórios reais.

### Q5. Com as permissões liberadas, algum `permission.asked` ainda é emitido?

**Não.** Foram 0 pedidos de permissão em 4 execuções e 229 chamadas de ferramenta (bash, read, edit, write, skill), com `permission` em `allow` para tudo no `opencode.json`. Se um pedido aparecer, o driver aborta a sessão e classifica a etapa como erro de configuração.

*Evidência:* `runs/evidence/q2-q5-q8-runs.json` (`permission_asked`).

### Q6. O OpenCode funciona atrás do LiteLLM (ferramentas, streaming, cache de prompt)?

**Sim, pela rota compatível com OpenAI.** Não foi preciso testar a rota de passagem nativa.

- **Ferramentas:** na execução analisada, 63 chamadas concluídas e nenhuma com erro (34 bash, 14 edit, 10 read, 4 write, 1 skill).
- **Cache de prompt:** 97,7% dos tokens de entrada vieram do cache (1,52 milhão lidos do cache contra 36 mil sem cache). Sem isso, o custo seria várias vezes maior.
- **Streaming:** uma resposta curta chegou em 34 pedaços pelo gateway.

*Evidência:* `runs/evidence/q6-gateway.json`.

### Q7. A chave virtual com orçamento corta o gasto, e o gasto por execução é legível?

**Sim, desde que o LiteLLM conheça o preço do modelo.** Esse foi o achado mais importante para a operação:

- Com o modelo falso, a chave foi **recusada na segunda chamada** depois de passar do orçamento (HTTP 400, `budget_exceeded`), e outra chave seguiu funcionando.
- Com o modelo real, **o LiteLLM registrou gasto zero**, porque não tem esse modelo na tabela de preços. O teto de US$ 3 não cortaria nada. A correção foi declarar o preço por token no `.env` (`LLM_INPUT_COST_PER_TOKEN` e as variáveis vizinhas), copiado da lista pública do OpenRouter. Depois disso, o gasto passou a ser contabilizado cerca de 25% acima do que o OpenRouter cobra, o que torna o teto conservador.
- O gasto chega ao `/key/info` com alguns segundos de atraso. O relatório espera esse valor estabilizar antes de gravar.

*Implicação para a fábrica:* conferir a contabilização de gasto do modelo antes da primeira execução é obrigatório. Isso pode virar uma checagem automática no provisionamento: uma chamada mínima seguida da leitura do gasto, recusando a execução se o gasto ficar zero.

*Evidência:* `runs/evidence/q7-budget.json`, `tests/integration/test_budget.py`.

### Q8. Quanto custa e quanto demora cada etapa?

Com este modelo e este item pequeno:

| Etapa | Tempo ativo (média) | Faixa |
|---|---|---|
| propose | 43 s | 34 a 50 s |
| apply | 46 s | 38 a 59 s |
| execução inteira, com provisionamento | 104 s | 93 a 124 s |

O custo médio foi de **US$ 0,016 por execução** (de 0,014 a 0,021). Uma execução típica usou cerca de 47 chamadas ao modelo, 36 mil tokens de entrada sem cache, 1,5 milhão lidos do cache e 9 mil de saída.

Os limites configurados (15 min para propose, 30 min para apply, US$ 3 por execução) ficaram uma ou duas ordens de grandeza acima do observado.

*Evidência:* `runs/evidence/q2-q5-q8-runs.json` e o `report.json` de cada execução.

## Isolamento

- A chave real do provedor e a chave mestra do LiteLLM **não aparecem** no ambiente nem nos arquivos do sandbox. O sandbox só tem a chave virtual, e o arquivo usado para passá-la é apagado depois do `docker run`.
- O processo roda com uid 1000, sem root, com `--cap-drop ALL`, `no-new-privileges` e limites de CPU, memória e processos.
- O servidor só é publicado em `127.0.0.1`: conexões por qualquer outro IP da máquina são recusadas. Ele também exige senha (`OPENCODE_SERVER_PASSWORD`), e uma requisição sem senha recebe 401.
- Os dois servidores `opencode serve` que já existiam na porta 4096 não foram tocados.
- Ao final, nenhum container `orcspike.run` e nenhuma chave virtual restaram.

*Evidência:* `runs/evidence/isolation.json`, `tests/integration/test_isolation.py`.

## Limitações

- **O repositório e o item são pequenos.** Um item que toca vários arquivos, exige entender código existente ou tem testes lentos pode se comportar bem diferente, principalmente no apply.
- **A amostra é pequena:** 4 execuções de um único item com um único modelo. É um sinal, não uma taxa de confiabilidade.
- A sonda da Q3 usou um único item ambíguo, duas execuções por variante.
- A saída de rede do sandbox não foi restringida. Isso estava fora do escopo.
- O preço usado na contabilização vem da tabela do OpenRouter e foi copiado à mão. Uma mudança de preço não é detectada.

## Implicações para o v0

1. **O desenho se sustenta.** A frente "Dev faz propose e apply na mesma sessão, conferido por artefatos" funcionou sem nenhuma intervenção. Dá para seguir para o grafo LangGraph com uma frente.
2. **O driver do v0 deve partir de `session.py`.** A máquina de estados, o relógio de tempo ativo e a conferência injetada valem como estão. O nó do LangGraph troca o respondedor por um `interrupt()`.
3. **A instrução do Dev define se o HITL acontece.** Com "pergunte só se for bloqueante", as dúvidas de negócio somem: viram decisões silenciosas. Para a fábrica, o propose deve pedir que ambiguidades de requisito sejam perguntadas pela ferramenta. As perguntas chegam agrupadas, com opções e às vezes com recomendação, que é o formato ideal para o Agente de Produto responder (ou escalar para você) numa passada só. O nó do LangGraph pode tratar `question.asked` como `interrupt()` sem precisar adivinhar perguntas escritas em texto.
4. **A pré-revisão das specs não pode confiar no rótulo "suposição".** O agente nem sempre marca o que decidiu sozinho. O Agente de Produto deve comparar a change com o item do roadmap e com o resumo do explore, e não só ler a seção de suposições.
5. **O provisionamento deve verificar a contabilização de gasto** (Q7).
6. **A sessão longa é viável e barata** graças ao cache. Reaproveitar a mesma sessão do Dev para as voltas do Revisor, como previsto no modelo híbrido, deve custar pouco.
7. **O `.env` precisa de proteção.** Recriar o `.env` a partir do exemplo apagou a chave mestra e a senha do banco, e o gateway parou de subir. O v0 deve separar segredos gerados localmente (gerados automaticamente, num arquivo próprio) da configuração do provedor.
