# Notas de verificação (factory v0)

Cada seção registra os fatos medidos nas verificações do grupo 1 da change `add-front-graph`, que decidem partes do design. Ambiente: OpenCode 1.19.5 e LiteLLM v1.83.14 do spike, LangGraph 1.2.24, langgraph-api 0.19.1 e langgraph-cli 0.4.44.

A sonda está em `probes/opencode_api.py`. Os resultados brutos ficam em `probes/out/`, fora do git; o essencial está registrado aqui.

## 1.1 `messageID` gerado no cliente

- O `prompt_async` aceita `messageID` (padrão `^msg`) e devolve 204. A mensagem do usuário fica com exatamente esse ID, e `GET /session/{id}/message/{mid}` devolve 200; um ID inexistente devolve 404.
- **O servidor não deduplica.** Reenviar o mesmo `messageID` devolve 204 e gera outra resposta do agente: foram 4 mensagens antes e 5 depois. A detecção de reenvio tem que ser feita pelo cliente.
- **A ordem depende do tempo do ID.** Dois IDs gerados no mesmo instante e enviados com intervalo ficaram fora de ordem em relação às respostas do agente, que recebem ID do servidor na hora. Como o OpenCode decide a vez de responder pela ordem dos IDs, um ID gerado cedo e enviado depois de um reinício poderia ficar "mais antigo" que a última resposta.
- **Esquema adotado (1.1b), confirmado:** o ID é gerado na hora do envio, com o prefixo de tempo atual (`msg_` + 12 hex) e os 14 caracteres finais derivados de forma determinística da etapa (`run_id`, etapa e tentativa). A ordem ficou correta e o sufixo foi encontrado no histórico nos dois envios. Antes de enviar, o cliente procura no histórico um ID com aquele sufixo; se achar, não envia.

## 1.2 Template expandido x `/command`

- `GET /command` devolve `template`, com `$ARGUMENTS`, e também `agent`, `model`, `subtask` e `hints`.
- A mensagem do usuário criada por `/command opsx-propose ARGUMENTO-X` e a criada por `prompt_async` com o template expandido (`$ARGUMENTS` → `ARGUMENTO-X`) têm **o mesmo texto** (16.205 caracteres) e os mesmos campos.
- Conclusão: o `prompt_async` com o template expandido é equivalente ao comando. O plano B do D3 não é necessário.

## 1.3 Cliente encerrado no meio da execução

Comando de teste: `bash sleep 25 && echo fim > arquivo`, com o modelo real.

- **`/command`:** cortado pelo cliente aos 8 s. A sessão continuou `busy`, ficou ociosa cerca de 21 s depois e o arquivo foi escrito.
- **`prompt_async`:** devolveu 204 na hora, a sessão ficou `busy`, depois ociosa, e o arquivo foi escrito.
- Conclusão: nenhum dos dois aborta a execução quando o cliente desconecta. O `prompt_async` continua preferível, porque não deixa uma conexão pendurada.

## 1.4 Ferramentas desligadas e provedor por mensagem

- Os IDs de ferramenta do OpenCode 1.19.5 são `invalid`, `question`, `bash`, `read`, `glob`, `grep`, `edit`, `write`, `task`, `webfetch`, `todowrite`, `websearch`, `skill` e `apply_patch`. Não existe `patch`: a ferramenta de diff é `apply_patch`.
- Com `tools: {edit: false, write: false, apply_patch: false}`, o modelo real pediu para criar um arquivo com `write`. Respondeu "sem write", sem chamar nenhuma ferramenta, e o arquivo não foi criado.
- Com `model: {providerID: "litellm-review", modelID: "factory-model"}`, a mensagem do assistente registrou `providerID: litellm-review`, e o gasto subiu na chave do Revisor (0 → US$ 0,00126).
- Conclusão: dá para ter as chaves Dev e Revisor no mesmo sandbox, escolhendo o provedor por mensagem.

## 1.5 `langgraph dev` e LangGraph Studio

- **Persistência.** O `langgraph dev` persiste o estado em `.langgraph_api/core.sqlite`. Um grafo parado num `interrupt()` continuou com a mesma interrupção pendente depois de encerrar e subir o servidor de novo. O `Command(resume=…)` depois do reinício terminou o grafo normalmente.
- **Limite de tempo de job.** `BG_JOB_TIMEOUT_SECS`, com padrão de 86.400 s (24 h), comporta um apply de 30 min sem ajuste.
- **Saída de dados pelo servidor.** Com `LANGSMITH_TRACING=false` e sem `LANGSMITH_API_KEY`, o servidor não abriu nenhuma conexão TCP para fora de 127.0.0.1 durante a execução. A licença em modo dev é uma verificação local que não faz nada.
- **Studio.**
  - A página `https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2124` abriu **sem pedir login**.
  - No navegador embutido do app, as chamadas da página ao servidor local foram bloqueadas (`ERR_BLOCKED_BY_CLIENT`). Por isso, a operação de ponta a ponta pelo Studio tem que ser conferida num navegador comum, na tarefa 10.2.
  - Uma chamada a uma API do LangSmith devolveu 403 sem sessão. Não deu para saber se isso limita alguma função.
- **Atenção à privacidade.** A página do Studio carrega Datadog RUM **com gravação de sessão** (`/api/v2/replay`), Segment e Google Analytics. O conteúdo exibido no Studio, como o estado da frente, o texto das specs nas interrupções e as perguntas, pode ser capturado por essas ferramentas do navegador, mesmo com o trace do servidor desligado. Os segredos nunca entram no estado do grafo (D1 e D7), mas o conteúdo do repositório-alvo entra. Se isso não for aceitável para um repositório, a frente continua operável pela API local do `langgraph dev` (SDK ou `curl`), sem o Studio.

## 7.4 Agente de Produto com o modelo real

Sonda: `probes/product_real.py`, com `item-ambiguous.md`, `resumo.md` e uma change de exemplo com duas divergências plantadas. Modelo: o alias `factory-product`, que aponta para o modelo do provedor.

- **Perguntas (3).**
  - "Quantos níveis?" foi respondida com a opção "Três (alta, media, baixa)", citando o resumo.
  - "Prioridade padrão?" foi respondida com "media", citando o resumo.
  - "Comando para alterar a prioridade?" foi **escalada**, com o motivo: "as fontes só dizem que a prioridade é informada na criação... não dá para responder Sim ou Não sem supor algo". É o comportamento esperado, porque o resumo não fala de edição.
  - As duas citações foram encontradas pelo host, mesmo com as crases da marcação.
- **Pré-revisão: "divergente", com 5 divergências.**
  - As duas plantadas apareceram:
    - ordenação por prioridade: `contradicao_com_resumo`, com referência ao trecho "ordenar por prioridade fica para depois";
    - comando `prioridade <id> <nivel>`: `fora_do_escopo`, sem fonte.
  - Cada uma aparece duas vezes, uma por artefato (proposal e spec).
  - Apareceu também uma legítima que não foi plantada: `item_nao_coberto`. O resumo decide que um nível inválido faz o comando falhar, e a change não cobre isso.
- **Custo:** US$ 0,00099 nas duas chamadas.

## 10.1 Frente no `langgraph dev` com o mock-model

Script: `probes/devserver_e2e.py`. Ele sobe o `langgraph dev` como subprocesso e conduz a frente pela API local.

O `mock-model` só responde "pong", então o propose termina incompleto ("nenhuma change nova no workspace") e a frente para numa interrupção `falha_etapa`. Resultado:

1. **Início até a interrupção: 14 s.** Nesse tempo a frente provisionou o sandbox, criou a sessão, enviou o propose, rodou a conferência e chegou à interrupção.
2. **Servidor do grafo derrubado:** o container do sandbox continuou `running`, como deve acontecer com uma frente em pausa.
3. **Servidor de pé de novo:** a mesma interrupção continuava pendente.
4. **"tentar_de_novo":** a frente reencontrou o sandbox pelo `sandbox.json` e mandou a retomada **na mesma sessão** (2 mensagens do usuário numa sessão só). Como o modelo é o mock, a etapa parou de novo em `falha_etapa`.
5. **"abandonar":** estado final "falha". O container foi removido, nenhuma chave ficou ativa e `report.md` e `final.json` foram gravados. O repositório-alvo ficou só com a `main`.

## 10.2 Frente real pelo Studio (primeira rodada)

Rodada pelo usuário no LangGraph Studio, com o servidor `langgraph dev` local, o `item-ambiguous.md`, o `resumo.md` e o alvo `/tmp/alvo-todo-real` (cópia do toy-repo). Frente `f20261128-01a223d9`.

- **Estado final: pronta para integrar.** A branch `factory/f20261128-01a223d9` foi criada no alvo com dois commits, `factory(propose)` e `factory(apply)`. A `main` e a working tree do alvo ficaram intactas. O container foi removido e nenhuma chave ficou ativa.
- **Etapas:**

  | Etapa | Tempo ativo | Ferramentas | Resultado |
  |---|---|---|---|
  | propose | 51 s | 25 | change `add-task-priority` válida |
  | apply | 60 s | 49 | 10/10 tarefas, testes passando |
  | revisão | 16 s | 8 | aprovada na 1ª volta, com 2 sugestões |

  Nenhuma retomada.
- **Código entregue:** os 11 testes passam (5 originais e 6 novos). O CLI segue o resumo de decisões:
  - o nível aparece como `[alta]` na lista;
  - o padrão é `media`;
  - a ordem continua a de criação;
  - um nível inválido dá erro, com código de saída 2.
- **Pré-revisão do Produto: "divergente"**, com duas divergências reais que o Dev não marcou como suposição:
  - **decisão sem fonte:** tarefas antigas sem prioridade são lidas como `media`;
  - **fora do escopo:** atualização do README.

  Você aprovou mesmo assim, que é o uso previsto: a pré-revisão informa, não decide.
- **Perguntas: nenhuma** (zero `question.asked`). O resumo respondia tudo o que o item pedia, e o ponto que ele deixa aberto, editar a prioridade, não é necessário para o item. **A parte da 10.2 que pede "responder pelo menos uma pergunta escalada" não foi exercitada nesta rodada.**
- **Gasto: US$ 0,034.** Dev US$ 0,0215, Revisor US$ 0,0024 e Produto US$ 0,0102. O Produto só fez a pré-revisão, cujo prompt é o maior porque leva os artefatos.
- **Studio:** a frente foi iniciada e a aprovação das specs foi respondida por ele, com o servidor local.

## 10.2 Frente real com perguntas escaladas (segunda rodada)

Conduzida pela API local, com as decisões tomadas pelo usuário no chat. Entrada: `item-ambiguous.md`, **resumo de decisões vazio** e o alvo `/tmp/alvo-todo-2`. Frente `f20261128-01a223e2`.

- **Perguntas.** No propose, o Dev fez **3 perguntas numa única chamada da ferramenta**, todas com 3 opções: os níveis, como a lista exibe e como informar a prioridade no `add`. Sem resumo, o Agente de Produto escalou as três, explicando em cada uma que o item não define aquilo e o resumo está vazio. Uma única interrupção `pergunta` mostrou as três. As respostas do usuário foram entregues na mesma sessão (`entregue: true`) e aparecem nas specs.
- **Pré-revisão: "indisponível" (ReadTimeout).** A chamada ao modelo passou dos 180 s do cliente. A frente seguiu, como a spec manda, e o usuário aprovou as specs com base na própria leitura. **Custo inesperado:** essa chamada foi cobrada mesmo assim (US$ 0,079, quase 80% do gasto da frente). O provedor continuou gerando depois que o cliente desistiu. Melhorias a fazer:
  - pôr `max_tokens` nas chamadas do Produto;
  - dar uma nova tentativa em caso de timeout;
  - talvez enviar os artefatos de forma mais enxuta.
- **Decisões sem fonte que a pré-revisão deveria ter apontado:** tarefas antigas sem o campo são lidas como `media`, e o formato do rótulo não foi fixado na spec. O usuário viu as duas e aprovou.
- **Etapas:**

  | Etapa | Tempo ativo | Ferramentas | Resultado |
  |---|---|---|---|
  | propose | 42 s | 26 | concluída |
  | apply | 48 s | 35 | 10/10 tarefas |
  | revisão | 15 s | 7 | aprovada na 1ª volta |

  Nenhuma retomada.
- **Entrega.** A branch foi criada no alvo com os commits do propose e do apply, e a working tree ficou intacta. O container foi removido e nenhuma chave ficou ativa. Os 9 testes passam. O CLI mostra `[alta] [ ] 1 pagar conta`, usa `media` como padrão e rejeita um nível inválido com código 2.
- **Gasto: US$ 0,100.** Dev US$ 0,018, Revisor US$ 0,0025 e Produto US$ 0,079.
- **Observação lateral.** O log do container do LiteLLM registra as chaves virtuais na URL de `GET /key/info?key=...`. Elas são revogadas no fim da frente, mas vale trocar por uma consulta que não exponha a chave no log.

## Custo da pré-revisão: raciocínio sem controle

A pré-revisão da segunda frente expirou e mesmo assim custou US$ 0,079. Pelo histórico de gasto do gateway (`/spend/logs`), as chamadas de pré-revisão geravam muito mais tokens do que o resultado precisa, e eram quase todos de **raciocínio**:

| Chamada | Tokens de saída | Tempo | Custo (US$) |
|---|---|---|---|
| sonda 7.4 | 895 | 3 s | 0,0007 |
| 1ª frente | 16.229 | 58 s | 0,010 |
| 2ª frente | 131.072 (teto do modelo) | 5 min | 0,079 |

As chamadas de perguntas ficaram em 300 a 900 tokens.

Medições sobre os artefatos reais da 2ª frente:

- **`max_tokens` 4.000 sozinho:** 4 de 4 chamadas gastaram os 4.000 tokens em raciocínio e devolveram conteúdo vazio. O teto evita a conta alta, mas a pré-revisão fica sempre indisponível.
- **`reasoning_effort: low` do LiteLLM:** sem efeito, porque o modelo está configurado como `deepseek/...` apontando para o OpenRouter.
- **`reasoning: {effort: low}` (OpenRouter):** de 1.700 a 3.300 tokens, de 4 a 10 s, JSON válido, cerca de US$ 0,0013 por chamada.
- **`reasoning: {enabled: false}`:** de 450 a 600 tokens, cerca de 1,5 s, JSON válido, cerca de US$ 0,0005 por chamada.
- **Qualidade:** `low` e `off` apontaram as mesmas decisões sem fonte (tarefas antigas lidas como `media`, formato do rótulo) e o README como fora do escopo.

**Lacuna encontrada.** As duas opções também marcaram como "decisão sem fonte" os níveis, o padrão e o `--priority`. Essas três decisões foram **respostas do usuário** às perguntas da frente. Pela spec atual, o Produto só usa o item e o resumo como fontes, e não enxerga as respostas dadas durante a frente.

**Correção aplicada.** As chamadas do Produto passaram a levar `max_tokens` (`FACTORY_PRODUCT_MAX_TOKENS`, padrão 8.000) e `reasoning` (`FACTORY_PRODUCT_REASONING`: `low` por padrão, `off` ou vazio). Tempo esgotado e resposta cortada no teto ganham uma nova tentativa. Com isso, o pior caso de uma pré-revisão fica em duas chamadas no teto, cerca de US$ 0,01.

**Verificação com o modelo real.** Fiz 5 pré-revisões seguidas com os padrões novos: 5 de 5 com JSON válido, de 6 a 9 s e US$ 0,001 cada. A sonda 7.4 repetida manteve o comportamento (2 respostas, 1 escalada, pré-revisão divergente) por US$ 0,0003.

## Decisões humanas como fonte do Agente de Produto

Na segunda frente, a pré-revisão marcava como "decisão sem fonte" o que o usuário tinha acabado de responder às perguntas escaladas. A spec só dava ao Produto o item e o resumo como fontes.

**Correção.** As decisões humanas tomadas na frente passaram a ser a terceira fonte do Produto, tanto nas respostas a perguntas quanto na pré-revisão, e a citação continua conferida no host. Entram as respostas de origem "humano" e as orientações de "ajustar". As respostas do próprio Produto não viram fonte.

**Verificação com o modelo real.** Refiz 3 vezes a pré-revisão dos artefatos da 2ª frente, com as três respostas do usuário como fonte:

- **Deixaram de ser apontados:** níveis, padrão `media`, `--priority` e exibição na ordem de criação, nas 3 rodadas.
- **Continuaram apontados, como deviam:**

  | Decisão sem fonte | Rodadas |
  |---|---|
  | tarefas antigas lidas como `media` | 3 de 3 |
  | tratamento de prioridade inválida (código 2 e `stderr`) | 3 de 3 |
  | formato do rótulo | 1 de 3 |
  | README fora do escopo | 1 de 3 |

- **Variação:** os dois últimos variam entre rodadas mesmo com temperatura zero. A pré-revisão é uma ajuda à leitura humana, não uma garantia de cobertura.
- **Custo:** US$ 0,005 nas três chamadas.

## Interface local: ponta a ponta com o mock-model (add-local-ui, 4.1)

Montagem: o `langgraph dev` com o `mock-model` e o `factory ui` na porta 8710. A frente foi conduzida pela interface no navegador embutido do app, que alcança o localhost quando a própria página está nele.

- **Lista:** mostrou as 3 frentes anteriores, com estado, estado final, etapa e gasto.
- **Nova frente:** o formulário de item e repositório abriu a visão da frente.
- **Pausa:** o nó `humano_falha` apareceu destacado, em vermelho, em poucos segundos, e a aba Pausa abriu sozinha com o formulário de falha de etapa. "Tentar de novo" foi enviado, a interface mostrou "Aguardando a frente…", a frente retomou na mesma sessão e parou de novo. "Abandonar" levou ao estado final "falha".
- **Chat do Dev:** durante a frente veio do sandbox, com a mensagem do propose e o "pong". Depois do fim veio da transcrição gravada.
- **Relatório:** mostrou as duas decisões humanas e a transcrição gravada.
- **Frentes antigas, sem transcrição:** o chat do Dev é reconstruído do `events.jsonl` (47 mensagens, 60 ferramentas e a pergunta). A volta 1 do Revisor aparece com o veredito, o Produto mostra as respostas humanas, e o diff vem por arquivo (9 arquivos).
- **Rede:** a página só fez requisições para `127.0.0.1:8710`.

Ajustes que o teste no navegador pediu:

- **Grafo ilegível.** Quase todo nó tem aresta condicional para `humano_falha` e `encerrar`, mais de 40 arestas. Essas saídas ficaram apagadas e fora do cálculo de layout, e o fluxo principal passou a ler de cima para baixo. A vista também centraliza no nó em pausa ou em execução.
- **Mensagem gigante.** O template do `opsx-propose` tem cerca de 16 KB e enterrava a conversa. Textos longos agora aparecem dobrados, com "mostrar tudo".
- **Pausas iguais não se distinguiam.** O detalhe da frente passou a trazer o id da interrupção, que muda a cada pausa nova.
- **Encerramento lento.** O `encerrar` levava cerca de 60 s, porque o gasto "assentado" esperava 20 s por chave até ficar positivo, e as chaves sem uso ficam em zero. Agora para quando o valor se repete 3 vezes.
- **Chave virtual no log.** O log do `langgraph dev` mostrava as chaves virtuais nas URLs (`/key/info?key=...`) registradas pelo `httpx` em nível INFO. A fábrica agora sobe esse logger para WARNING. O log de acesso do próprio LiteLLM ainda mostra a URL.

## Driver: texto final perdido em reconexão rápida

Um teste de integração do driver (`test_reconnect_in_new_process_sees_end_of_step`) falhava de vez em quando: a etapa terminava "concluída", mas com a última mensagem vazia.

**Causa.** Na reconexão rápida, a mensagem do assistente é criada antes de o driver assinar os eventos. Depois disso chegam só as atualizações das partes, sem o `message.updated`. O driver não sabia que aquela parte era do assistente e descartava o texto. Pelo histórico, a mensagem estava completa, com o "pong".

Isso não afetava só o teste. O veredito do Revisor é lido da última mensagem, e uma última mensagem vazia provocaria uma nova tentativa sem motivo ou até uma falha de etapa.

**Correção.** Quando a etapa termina, o texto final é lido do histórico da sessão, que é a fonte da verdade. Reproduzindo o caso 4 vezes seguidas, as 4 deram "pong".

## Interface local: frente real (add-local-ui, 4.2)

Rodada pelo usuário na interface (`factory ui`, `127.0.0.1:8710`), com o modelo real, o `item-ambiguous.md`, o resumo vazio e o alvo `/tmp/alvo-todo-3`. Frente `f20261129-01a2288d`.

| | |
|---|---|
| Estado final | pronta para integrar (change `add-task-priority`) |
| Gasto | US$ 0.0305 (dev 0.0207, review 0.0073, product 0.0025) |
| Etapas | propose 94 s ativos, apply 41 s (10/10 tarefas, testes passando), revisão 24 s (aprovada na volta 1) |
| Perguntas | 4, todas respondidas pelo humano no formulário |
| Specs | aprovadas pelo formulário |
| Transcrições | `sessoes/dev.json` (37 mensagens) e `sessoes/revisor-1.json` (10) |
| Limpeza | sem contêiner e sem chave virtual da frente; branch `factory/f20261129-01a2288d` no alvo com os commits de propose e apply |

O que funcionou: a frente foi iniciada, as pausas foram respondidas e o resultado foi visto só pela interface, sem Studio e sem `curl`.

O que atrapalhou:

- **O `langgraph dev` reiniciava no meio da frente.** Sem `--no-reload`, ele observa o repositório inteiro. Cada arquivo que o Dev gravava em `factory/runs/<id>/workspace` provocou um reinício do servidor: foram 3 durante esta frente, em 18:25, 18:28 e 18:29. Arquivos gravados por frentes de outras sessões em `.claude/worktrees/` também provocavam reinícios. A cada reinício, o servidor espera até 180 s (`BG_JOB_SHUTDOWN_GRACE_PERIOD_SECS`) a execução em andamento e depois a cancela. Aqui os trechos terminaram dentro desse prazo. Um apply mais longo teria sido cortado no meio do nó e dependeria da retomada. A interface ficou alguns segundos sem resposta a cada reinício. **Correção:** o README e a sonda `devserver_e2e.py` passaram a usar `--no-reload`.
- **A pré-revisão acusou "divergente" por detalhes de implementação.** Ela apontou como `decisao_sem_fonte` a leitura de tarefas antigas como prioridade média, o lugar da validação no `main` e a grafia exata dos valores. Apontou também, como fora do escopo, a documentação do `--priority` no README. São escolhas de desenho das specs, não decisões de produto, e o humano aprovou. Fica como ruído conhecido da pré-revisão.

# Notas de verificação (change `add-run-server-and-panel`)

Fatos medidos no grupo 1 da change, que decidem partes do design do servidor de execuções. Ambiente: Python 3.14.4, LangGraph 1.2.24, `langgraph-checkpoint-postgres` e psycopg instalados na hora pelo `uv`, Postgres 17, Keycloak 26.4, Caddy 2, Authlib 1.9.10 e joserfc 1.8.0.

As sondas usam as dependências falsas de `tests/graph_support.py`: não sobem sandbox e não gastam tokens.

## 1.1 `stream_events(version="v3")` com o grafo da frente

Sonda: `probes/stream_v3.py`. A frente roda numa thread, do início até a aprovação das specs, e depois até o fim.

- **Forma A (`stream_events(version="v3")`).** O fluxo principal só trouxe eventos `values` e `custom`: 9 eventos até a aprovação (8 `values`, 1 `custom`) e 12 depois dela.
  - **Início e fim de nó não aparecem**, mesmo com o `TasksTransformer` registrado. Ele entrega os dados só na projeção `run.tasks`, fora do envelope e sem número de sequência.
  - **`lifecycle` não trouxe nada.** O transformador acompanha subgrafos, e a frente não tem nenhum.
  - **A interrupção vem no último `values`**, em `params.interrupts`, com identificador e conteúdo.
  - O `seq` é crescente e sem lacuna, mas recomeça a cada execução.
  - A chamada emite `LangChainBetaWarning: The v3 streaming protocol on Pregel is experimental`.
- **Forma B (`stream(stream_mode=["tasks", "custom", "values"])`).** Trouxe tudo o que o painel precisa: início e fim de cada um dos 8 nós até a aprovação, o evento `custom` dentro do `dev_acompanhar` e a interrupção em `values["__interrupt__"]`, com identificador.
- **Resposta por identificador.** `Command(resume={<id da interrupção>: valor})` retomou a frente, que terminou em "pronta para integrar".

**Decisão (D3): forma B.** A forma A não cumpre o critério do design, porque não entrega início e fim de nó no fluxo de eventos. O envelope do protocolo e o número de sequência por thread ficam por conta do servidor, que já precisava deles para gravar os eventos.

## 1.2 Checkpoint em Postgres entre dois processos

Sonda: `probes/pg_resume.py`, com um Postgres descartável.

- Um processo levou a frente até a aprovação das specs. Outro processo, sobre o mesmo banco, encontrou a mesma interrupção, **com o mesmo identificador**, e a retomou até "pronta para integrar".
- O `PostgresSaver` síncrono funcionou no Python 3.14, com `setup()` criando as tabelas.

## 1.3 Morte do processo no meio do `dev_acompanhar`

Mesma sonda. O "agente" falso chama `os._exit(42)` dentro do acompanhamento do propose, o que equivale a um `kill -9`: nenhum `finally` roda. Os envios ficam num arquivo, para serem contados depois da morte. Outro processo chama o grafo sem entrada nova.

| `durability` | Último checkpoint gravado | Nó seguinte ao retomar | Envios do propose | Chegou à aprovação |
|---|---|---|---|---|
| `async` (padrão) | passo 2, com 4 checkpoints | `dev_preparar` | 1 | sim |
| `sync` | passo 4, com 6 checkpoints | `dev_acompanhar` | 1 | sim |

- **Com `async`, a morte perdeu os checkpoints de `dev_preparar` e `dev_enviar`**, que já tinham terminado. Em quatro repetições o resultado foi o mesmo em três; numa, não havia checkpoint nenhum a ler antes da retomada. A frente chegou ao fim certo assim mesmo, porque os dois nós refeitos são idempotentes: o contador de envios volta ao valor anterior, a chave de envio sai igual e o driver não reenvia.
- **Com `sync`, a retomada começa exatamente no nó que morreu.**

**Decisão (D5 e D6): o servidor roda o grafo com `durability="sync"`.** Custa uma escrita síncrona por nó, irrelevante diante de nós que duram minutos, e deixa o estado lido depois de uma queda igual ao que de fato aconteceu.

## 1.4 Parada cooperativa do acompanhamento

Sonda: `probes/stop_follow.py`. O `follow` real acompanha uma sessão ocupada, sem nenhum evento chegando. O protótipo consulta um `should_stop` a cada volta do laço de espera.

| `poll_s` | Atraso entre o pedido e o retorno (5 medidas) |
|---|---|
| 0,5 (padrão do driver) | 0,11 a 0,48 s |
| 0,1 | 0,01 a 0,08 s |

- O atraso é limitado pelo `poll_s`, porque o laço acorda a cada `poll_s` mesmo sem eventos.
- A sessão recebeu o abort, e o tempo ativo contado até ali foi preservado.

**Decisão (D7): mantida.** A consulta entra no laço do `follow`, ao lado do tempo esgotado.

## 1.5 Login OIDC e fluxo de eventos pelo proxy

Sonda: `probes/auth_sse/`. São três peças: um servidor mínimo com a Authlib e uma rota SSE protegida (`server.py`), um Keycloak 26.4 em `start-dev` com o realm de exemplo `docker/keycloak/factory-dev-realm.json`, e um Caddy com `tls internal` na frente (`Caddyfile`).

- **Authlib no Python 3.14.** O Authorization Code com PKCE (S256) concluiu. O papel de cliente chega no token de acesso, em `resource_access.factory.roles`. A audiência só traz `factory` por causa do mapeador de audiência no cliente; sem ele o `aud` seria `account`.
- **Papel exigido.** O usuário sem o papel recebeu 403 com o nome do papel e ficou sem sessão.
- **Sem sessão.** `POST /sse` devolveu 401.
- **SSE pelo proxy com TLS, medido por um cliente HTTP** (`client.py`): 10 eventos enviados a cada 0,5 s chegaram com atraso máximo de 0,001 s e intervalo de 0,499 a 0,501 s. O Caddy não reteve nada.
- **SSE num navegador de verdade, direto em `http://127.0.0.1:4420`:** login pela tela do Keycloak, cookie de sessão `Secure`, `HttpOnly` e `SameSite=Lax`, e `fetch` com `POST` lendo o corpo em fluxo. Os 10 eventos chegaram com atraso máximo de 0,001 s.

**Configuração do proxy que funcionou.** O `reverse_proxy` do Caddy sem nenhuma opção de flush: ele já descarrega respostas `text/event-stream` na hora. O uvicorn precisa de `--proxy-headers --forwarded-allow-ips 127.0.0.1`, para montar a URL de retorno do login com o endereço público (`https://localhost:4443/auth/callback`).

**Navegador através do proxy.** Conferido depois, junto com a tarefa 9.2 (seção "Navegador e modelo real", abaixo).

**Achados para a implementação:**

- **O log de acesso do uvicorn grava a URL de retorno com `code=` e `state=`.** Foram 5 linhas assim na sonda. A spec proíbe o código de autorização nos logs, então a tarefa 5.5 precisa tirar a query da rota de retorno do log de acesso.
- **Os cookies do Keycloak são `Secure; SameSite=None` mesmo por http.** Navegadores os aceitam em `127.0.0.1` e `localhost`, que contam como contexto seguro. Fora de loopback, um Keycloak por http quebra o login: o de desenvolvimento só serve na própria máquina.
- **O `httpx` não devolve cookie `Secure` por http** e recria o jar com a política padrão a cada requisição. O cliente da sonda monta o cabeçalho à mão para o envio do formulário do Keycloak. Os testes do servidor não dependem disso, porque usam um emissor falso.
- **Emissor.** Em `start-dev`, o emissor do realm segue o endereço usado na requisição. O servidor e o navegador precisam chegar ao Keycloak pelo mesmo endereço.

## Implementação (grupos 2 a 8)

Fatos medidos durante a implementação, além das verificações do grupo 1.

- **Identificador depois de uma resposta recusada.** Quando a frente recusa uma resposta e volta a interromper dentro do mesmo nó, a interrupção nova tem **outro identificador** (o identificador inclui a posição da chamada de `interrupt()` no nó). Retomar com o identificador antigo do mesmo nó também funciona no LangGraph, e substitui a primeira resposta; por isso o servidor só aceita `input.respond` para uma interrupção que a tabela `interrupts` tem como pendente.
- **Authlib e log.** A Authlib registra o `code_verifier` do PKCE em DEBUG (`authlib.integrations.base_client.sync_app`). O servidor mantém `authlib`, `httpx`, `httpx2`, `httpcore` e `httpcore2` em WARNING e tira a query do log de acesso. O teste que força a falha na troca do código inspeciona o log em DEBUG.
- **Authlib e `httpx2`.** Com o `httpx2` instalado (ele vem com o `langgraph-sdk`), a Authlib usa esse cliente, e um transporte do `httpx` não serve nele. O emissor OIDC falso dos testes é um servidor HTTP em loopback.
- **Fluxo de eventos.** Um assinante parado em espera recebe um evento novo em menos de 0,5 s (teste `test_reconnect_since_a_sequence...`). A reconexão com `since=40`, com 80 eventos chegando durante a reabertura, entrega de 41 a 120 sem repetição e sem lacuna.
- **Parada de etapa pelo servidor.** O cancelamento durante o apply leva à interrupção `falha_etapa` em menos de 5 s, medido de ponta a ponta pela API (pedido HTTP, registro em memória, driver falso, checkpoint, evento).
- **Painel num navegador.** Com `probes/panel_demo.py` (servidor de verdade, agente de mentira) e o Keycloak de desenvolvimento, no navegador embutido do aplicativo: login pela tela do Keycloak, início de uma frente, progresso chegando ao vivo, aprovação das specs pelo formulário, interrupção do apply com confirmação e a decisão de falha de etapa com a causa "interrompida pelo operador" em 3 s. Reabrir a execução reconstruiu os nós e o progresso desde o início. Todas as requisições do painel foram para `127.0.0.1:4420`; a política de conteúdo `default-src 'self'` não bloqueou nada.
- **Desenho do grafo.** Com todas as arestas no cálculo, o layout do `dagre` ficou ilegível: quase todo nó tem saída para `encerrar` e `humano_falha`. O painel calcula o layout sem as arestas de chegada desses nós (menos uma) e as desenha apagadas.

### Ambiente real (tarefas 7.6, 9.1 e 9.3), em 29/11/2026

Rodado a partir do worktree, com o gateway que já estava no ar (porta 4410), a imagem `orcfactory-agent:0.1`, o `mock-model` e o `factory/.env` e o `factory/.secrets.env` copiados do checkout principal. O Postgres do servidor e o Keycloak de desenvolvimento subiram por `docker run`, com a mesma imagem, as mesmas variáveis e o mesmo arquivo de realm do `compose.yaml`, porque o projeto compose `orcfactory` é um só na máquina e subir a partir do worktree recriaria o LiteLLM em uso.

- **9.1, `probes/server_e2e.py`.** Passou inteira. Sem token, 401; com o token de `bruno` (sem o papel), 403; caminho livre no lugar do nome do repositório, 400. A frente chegou a `falha_etapa` ("nenhuma change nova no workspace") em 14 s. Com o servidor derrubado, o sandbox continuou `running`; depois da subida, a interrupção seguia pendente com o **mesmo** identificador. "Tentar de novo" mandou a retomada na mesma sessão do agente (2 mensagens de usuário) e voltou a interromper com identificador **novo**. "Abandonar" terminou em `falha`, sem sandbox e sem chave ativa; o relatório, lido pela API, atribui as duas decisões a `ana`, e o repositório ficou só com a `main`.
- **7.6, comandos do README como escritos.** `factory serve init` acrescentou só as duas chaves que faltavam em `.secrets.env`. Com as três variáveis `FACTORY_OIDC_*` no `.env`, o `repos.toml` com o repositório de exemplo e `FACTORY_MODEL_MODE=mock-model`, o `factory serve` subiu em 4420 e o bloco de `curl` do README, extraído do arquivo e executado sem alteração, criou a thread, iniciou a frente, mostrou `interrupted` com `falha_etapa` em 18 s (com o `FACTORY_MAX_RESUMES` do `.env`), recebeu 21 eventos pelo fluxo e encerrou com "abandonar" (`idle`, `final_state` `falha`, relatório em 200 com "por **ana**"). Dois desvios do texto: o repositório de exemplo ficou fora de `/tmp`, e o Postgres escutou em 4421 por `docker run` em vez do `gateway up`.
- **Encerramento demora com gasto zero.** Entre o "abandonar" e a thread sair de `busy` passaram 49 s. O nó `encerrar` espera o gasto assentar no gateway (`settled_spend`, até 20 s por chave), e uma chave com gasto zero espera o prazo inteiro; com o `mock-model` as três ficam em zero. Vem da v0 e vale também no `langgraph dev`. O README passou a avisar.
- **`FACTORY_SESSION_KEY` só vem do arquivo.** A chave das sessões é lida apenas de `.secrets.env`, não do ambiente do processo; a URL do banco e as variáveis OIDC aceitam os dois.
- **9.3, convivência.** `probes/devserver_e2e.py` passou com o `langgraph dev` do worktree (interrupção em 8 s, sandbox de pé com o servidor parado, mesma interrupção depois da subida, retomada na mesma sessão, abandono sem sandbox e sem chave). A suíte completa, com Docker, gateway, Postgres e Keycloak e sem os testes `llm` (que gastam tokens do modelo real), deu **213 aprovados** em 7 min 42 s.

### Navegador e modelo real (tarefas 1.5, 5.6 e 9.2), em 29/11/2026

Rodado a partir do worktree, com o gateway que já estava no ar. O Keycloak subiu pelo comando do README, `factory keycloak up`, que só cria o container `keycloak` (`up -d --no-deps`) e não toca no LiteLLM. O Postgres do servidor subiu pelo mesmo `compose.yaml`, só o serviço `server-db`, num projeto compose à parte (`-p orcfactory-verif`), para não criar o volume `server-db` do projeto `orcfactory` com uma senha que o checkout principal não tem. O painel foi construído do zero (`node_modules` e `dist` apagados, `npm ci && npm run build`).

**Navegador.** Google Chrome 158 (`--headless=new`), com um perfil descartável e `--ignore-certificate-errors-spki-list` apontando para a chave da autoridade intermediária do Caddy local: o perfil confia só nela, e nada mudou no perfil da pessoa nem no sistema. O navegador embutido do aplicativo recusa essa autoridade, como registrado na 1.5. O proxy foi o `probes/auth_sse/Caddyfile` (`https://localhost:4443`, `tls internal`, `reverse_proxy 127.0.0.1:4420`), e o servidor subiu com `FACTORY_PUBLIC_URL=https://localhost:4443`.

- **5.6, login pelo Keycloak do comando.** Os dois testes `keycloak` passaram contra ele. No navegador, pelo proxy, `bruno` caiu em "Acesso recusado", com o nome do papel que falta, e `ana` entrou no painel. As variáveis do `.env` são as três do README, com os valores do arquivo do realm.
- **1.5, navegador através do proxy com TLS.**
  - O login voltou a `https://localhost:4443/auth/callback`, e o cookie `factory_session` chegou `Secure`, `HttpOnly` e `SameSite=Lax`.
  - Sem sessão, `/threads/search`, `/api/pending` e o fluxo de eventos responderam 401 pelo proxy.
  - **Atraso dos eventos.** Uma aba do mesmo Chrome abriu o fluxo da frente pelo proxy durante 15 min e comparou a hora de chegada com o `timestamp` que o servidor põe em cada evento (mesmo relógio). Foram 153 eventos ao vivo, com atraso mínimo de 4 ms, mediana de 6 ms e máximo de 15 ms. Nem o Caddy nem o navegador retiveram nada.
- **9.2, frente inteira pelo painel, com o modelo real** (`deepseek/deepseek-v4.1-flash-1017` pela OpenRouter, nos três papéis). Entrada: `fixtures/item-ambiguous.md`, resumo de decisões vazio, repositório `toy` (cópia do toy-repo pelo `factory toy-repo`). Frente `f20261129-9a971a0e`, de 11:54:33 a 12:00:40, contando o tempo das decisões.
  - **Pergunta escalada.** No propose o Dev fez 4 perguntas numa chamada. O Agente de Produto escalou as quatro, com motivo ("o item não define… o resumo e as decisões humanas estão vazios"). O painel mostrou cada pergunta com as opções, o motivo recolhível e o campo "Outra resposta". Respondi pelo formulário com as opções recomendadas.
  - **Aprovação das specs.** A change `add-task-priority` chegou com proposal, design, spec e tasks. A pré-revisão deu "divergente": uma `contradicao_com_resumo` (a resposta humana dizia "média" e a spec grava `media` em ASCII, aceitando as duas grafias) e duas `decisao_sem_fonte` (código de saída 2 em valor inválido; comportamento com id inexistente). Aprovei pelo painel.
  - **Interrupção e retomada do apply.** 20 s depois de o apply começar, com 8 ferramentas executadas, o botão "Interromper etapa" e a confirmação levaram à interrupção `falha_etapa` ("interrompida pelo operador") em 5 s. Com "Tentar de novo", o apply terminou em 18 s (9/9 tarefas, testes passando).
  - **Revisão e entrega.** O Revisor aprovou na 1ª volta (39 s). Estado final **pronta para integrar**. A branch `factory/f20261129-9a971a0e` tem os commits `factory(propose)` e `factory(apply)`, a `main` e a working tree do alvo ficaram intactas, o container foi removido e nenhuma chave da frente ficou ativa no gateway. Os 20 testes da branch passam.
  - **Autoria.** O relatório lista as três decisões (pergunta, aprovação das specs, falha de etapa) "por **ana**", com a hora de cada uma.
  - **Gasto:** US$ 0,0266 (Dev US$ 0,0176, Revisor US$ 0,0058, Produto US$ 0,0032).
  - **Só a origem do servidor.** A aba do painel ficou aberta do login à entrega. O Resource Timing dela registrou 140 requisições (abaixo do limite de 250 do buffer), todas para `https://localhost:4443`: 137 `fetch`, o script, a folha de estilo e o ícone. Reabrindo a execução, a lista e a tela de nova frente numa aba nova, com cada requisição escutada pelo protocolo de depuração do Chrome, foram 17 requisições, todas à mesma origem, e nenhuma falhou.
- **Defeito encontrado e corrigido.** Na pré-revisão, o painel mostrava as chaves cruas `cause`, `tipo`, `trecho` e `referencia`. Ganharam rótulo em `Context.tsx`, e o teste da pré-revisão passou a conferir isso.

### O que ainda não foi verificado

- **Reinício do servidor no meio de uma etapa, com agente real.** A sonda 9.1 derruba o servidor durante uma pausa; com o `mock-model` as etapas duram poucos segundos.
- **Acesso de outra máquina.** O proxy só escutou em loopback, com a autoridade interna do Caddy; um endereço do time, com certificado público, não foi montado.
- **Keycloak do time.** A tabela de criação do cliente e do papel no README não foi seguida num Keycloak que não seja o de desenvolvimento, que já vem com tudo pronto no realm.

### Cenários das specs e onde são conferidos (tarefa 9.4)

Os 81 cenários das quatro specs foram conferidos um a um contra os testes, por uma leitura independente da minha (um subagente sem acesso ao que eu achava coberto). O resultado da primeira passada: 68 com teste que afirma o THEN, 11 parciais, 2 só com verificação manual, nenhum sem nada. As 13 lacunas foram fechadas com teste; uma delas era defeito de verdade.

- **Defeito encontrado: o painel apagava o rascunho de uma resposta recusada.** A spec do painel pede que o preenchido fique no formulário quando a frente recusa a resposta. O teste antigo usava um componente de apoio que nunca limpava o rascunho e passava por construção. Na tela de verdade (`RunView`), o rascunho era limpo sempre que a pendência mudava sem recusa, e entre a resposta e a volta do servidor a pendência fica vazia: o formulário voltava em branco. Corrigido (só limpa quando chega uma decisão nova que não é recusa) e coberto por `RunView.test.tsx`, que falhava antes da correção.
- **Depois das lacunas fechadas:** 218 testes de Python aprovados (209 na rodada sem Docker nem gateway, mais os 9 de Docker e gateway aprovados na rodada completa anterior, que não mudaram), 45 do painel, `tsc` e `npm run build` sem erro, e a `devserver_e2e.py` rodada de novo.
- **Teste intermitente no servidor.** O das pendências iniciava duas frentes juntas e afirmava a ordem da lista, que vem da pendência mais antiga para a mais nova; falhou uma vez na rodada completa. Agora espera a primeira pausar antes de iniciar a segunda.
- **Teste intermitente no painel.** O de início de frente escolhia o repositório antes de a lista chegar e falhava em cerca de uma rodada a cada três. Agora espera a opção aparecer; 12 rodadas seguidas sem falha.

| Capacidade | Cenários | Onde são conferidos |
|---|---|---|
| `run-server` | 29 | `tests/server/test_api.py`, `test_executor.py`, `test_events.py`, `test_store.py` e `tests/test_config.py`. Acrescentados nesta conferência: a mesma sessão do agente no acompanhamento refeito depois do reinício; a segunda instância subida pelo comando sai com código 2 sem retomar nem acompanhar nada; o comando `factory serve init` (antes só a função era testada) |
| `operator-auth` | 19 | `tests/server/test_auth.py` (emissor falso), `test_keycloak.py` (Keycloak de desenvolvimento) e `test_api.py`. Acrescentados: a sessão que vence com o formulário aberto (401, pendência intacta, resposta aceita depois de sessão nova); o endereço de escuta e o `forwarded_allow_ips` que chegam ao `uvicorn`; o filtro do log de acesso instalado junto com a aplicação |
| `operator-panel` | 19 | `panel/src/components/components.test.tsx`, `RunView.test.tsx`, `reducer.test.ts`, `form.test.ts`, `origem.test.ts` e, do lado do servidor, `test_api.py` (política de conteúdo, servidor sem o painel). Acrescentados: a tela da execução inteira com o fluxo simulado (abre do início, reabre do último evento sem repetir, rascunho da recusada, botão de interromper ligado ao cancelamento, relatório da frente pronta para integrar), a navegação depois de iniciar, as divergências da pré-revisão, a escolha com texto livre e a varredura do código por endereços de outra origem |
| `front-graph` (delta) | 14 | `tests/test_graph.py` e `tests/test_session.py`. Acrescentados: a interrupção durante o propose e os tokens no registro da etapa interrompida |

O que continua sem teste automatizado, por depender de ambiente:

- **Reinício durante uma etapa, com agente real.** O teste usa o driver falso. A sonda `server_e2e.py` derruba o servidor durante uma pausa, não no meio de uma etapa: com o `mock-model` a etapa dura poucos segundos. (A versão anterior desta tabela dizia que a sonda cobria; não cobre.)
- **Só alcançável da própria máquina.** Conferido pelo endereço que o servidor passa ao `uvicorn`, não por uma tentativa de conexão de outra máquina.
- **Requisições só para a origem do servidor, num navegador.** Conferido pela política de conteúdo, pela varredura do código e, à mão, no navegador com o servidor de demonstração e, com o modelo real e o proxy com TLS, na tarefa 9.2 (140 requisições, todas à origem).
- **Operação sem identidade no `langgraph dev`.** Conferido pela `devserver_e2e.py`, que passou a registrar o autor: as duas decisões saíram com `local`.

# Notas de verificação (change `add-declarative-flows`)

Fatos medidos no grupo 1 da change, que decidem partes do desenho do motor de fluxos. Ambiente: Python 3.14, LangGraph 1.2.24, `langgraph-checkpoint-postgres` 3.2.1, Postgres 17.

## 1.1 `Send` com limite de paralelismo e retomada depois de uma queda

Sonda: `probes/send_resume.py`. Um grafo mínimo distribui 4 ramos por `Send` (durações 0,3 s, 3 s, 3 s e 1 s), com `durability="sync"` sobre Postgres. O processo A morre (`os._exit`) quando o ramo 0 terminou e os ramos 1 e 2 estão em andamento. O processo B chama o grafo sem entrada nova. Três rodadas de cada modo.

| Limite | Pico de ramos ao mesmo tempo | O ramo concluído antes da queda rodou de novo? |
|---|---|---|
| `max_concurrency=2` na configuração | 2 | **sim, nas 3 rodadas** |
| semáforo de 2 dentro do nó do ramo | 2 | não, nas 3 rodadas |

- **Com `max_concurrency`, a escrita do ramo concluído não chegou ao banco.** A consulta à `checkpoint_writes` logo depois da queda só tinha as escritas do `__start__` e do `prep`, mesmo 0,3 s depois de o ramo 0 terminar. O `put_writes` do LangGraph envia a gravação ao mesmo executor em segundo plano que roda as tarefas, e o `max_concurrency` limita esse executor. Com os dois lugares ocupados pelos ramos 1 e 2, a gravação ficou na fila.
- **Com o semáforo**, todos os ramos entram no superpasso, só 2 trabalham ao mesmo tempo, e a escrita de cada ramo concluído é gravada na hora. Na retomada, só os ramos sem escrita rodam. O resultado final teve os 4 ramos.

**Decisão (D5): o paralelismo do `forEach` é um semáforo do processo, por `(thread, tarefa, volta)`, dentro do nó do ramo.** O servidor é instância única, então todos os ramos de um Run rodam no mesmo processo.

## 1.2 Agentes do OpenCode num `opencode.json` gerado por Run

Sonda: `probes/opencode_agents.py`, com o modelo real (`factory-dev` e `factory-review`). A imagem `orcfactory-agent:0.1` subiu com `--entrypoint opencode … serve`, com um diretório de trabalho vazio e sem git. Foi montado um `opencode.json` com dois agentes, `alfa` e `beta`, cada um com provider e chave virtual próprios (`litellm-alfa`, `litellm-beta`), system prompt com um marcador próprio e permissões próprias (bash liberado no `alfa` e negado no `beta`).

- **`GET /agent`** lista os dois com o modelo, o modo `primary`, o prompt e as regras de permissão do arquivo.
- **O campo `agent` no corpo do `prompt_async`** escolhe o agente. As mensagens de cada sessão saíram com `agent`, `providerID` e `modelID` do agente pedido.
- **O system prompt vem do agente.** Cada modelo repetiu o próprio marcador (ALFA-7731 e BETA-2209).
- **Ferramenta negada some da lista.** O `alfa` rodou o `echo` com o bash. O `beta` respondeu que a ferramenta não estava disponível. Não houve pedido de permissão nenhum, então a regra `deny` não para a sessão.
- **O gasto lido logo depois foi 0,0** nas duas chaves. É o mesmo atraso de contabilização do gateway já visto na v1 (`settled_spend`).

**Decisão (D6): mantida.** O `opencode.json` do Run declara um provider e um agente por agente do fluxo, e cada mensagem leva o nome do agente. A entrada da imagem do agente da fábrica exige git, por isso o sandbox de um fluxo sobe com `--entrypoint opencode`.

## 1.3 Saída controlada montada à mão

Sonda: `probes/egress_scope.py`, com a imagem `docker/Dockerfile.egress` (saída e dono do netns) e uma imagem só da sonda (`probes/egress/Dockerfile.scan`, com nmap, tcpdump e Python). A montagem é a do D8:
- uma rede interna `10.232.0.0/24` (`internal`);
- o dono do netns em `.3`, com a rota padrão para a saída em `.2`;
- o sandbox com `--network container:<dono>`, `--cap-drop ALL` e só `NET_RAW`;
- a saída, ligada à interna, a uma "LAN" `10.231.0.0/24` (alvo em `.10`, host fora do escopo em `.20`) e à `orcfactory-net`.

O escopo é `10.231.0.0/28`, que contém o alvo e o gateway da "LAN", ou seja, a própria máquina. As regras ficam numa cadeia `forward` com política de descarte: libera conexões já estabelecidas, o LiteLLM na porta 4000, nega a lista de exclusões e libera o escopo. Também há masquerade na saída e uma cadeia `input` que descarta tudo o que vem do sandbox para a própria saída. As exclusões são todas as sub-redes do Docker (menos a "LAN" da sonda), todos os IPv4 da máquina e `127.0.0.0/8`.

| Tentativa, de dentro do sandbox | Resultado |
|---|---|
| alvo `10.231.0.10:8080` (root e uid 1000) | conecta |
| host fora do escopo `10.231.0.20:8080` | bloqueada (sem resposta) |
| máquina da fábrica: `10.231.0.1`, `172.30.0.5` e `10.213.0.1`, porta 22 | bloqueada |
| internet `1.1.1.1:443` | bloqueada |
| LiteLLM `172.27.0.2:4000` | conecta |
| a própria saída `10.232.0.2:22` | bloqueada |
| `nmap -sT` no alvo, uid 1000 | `8080/tcp open` |
| `nmap -sS` no alvo, root com `NET_RAW` | `8080/tcp open` |
| `nmap -sS` no alvo, uid 1000 | recusado: "requires root privileges" |
| `nmap -sS` / `-sT` no host fora do escopo | `filtered` |
| `ip route replace default …` | `Operation not permitted` |
| SYN montado à mão num socket de pacote para o host fora do escopo, com MAC de destino de broadcast, do bridge do host na rede interna e da saída | nenhum SYN chegou (tcpdump no host fora: 0) |
| controle: o mesmo SYN para o alvo, pela saída | chegou (3 de 3) |

- **A primeira rodada não vale.** O `nft -f` recusou a cadeia de NAT escrita numa linha só, e a saída ficou sem regra. A sonda agora para quando as regras não carregam.
- **O socket de pacote não escapa.** Na rede interna só estão o dono e a saída, e o bridge do host nessa rede não encaminha para fora. Qualquer destino externo passa pelo `forward` da saída.
- **`-sS` exige root dentro do container.** Com usuário comum, o `NET_RAW` concedido pelo Docker não chega ao processo. Capacidade por arquivo no `nmap` não ajudaria, porque o sandbox roda com `no-new-privileges`.

**Decisão (D8): roteador mantido; sandbox sem root e sem `NET_RAW`; o recon usa `-sT`.** Rodar o agente como root deixaria arquivos do root na pasta da execução. O `-sT` funcionou atrás da saída, e o desenho de roteador continua impedindo o escape mesmo que um sandbox venha a ter `NET_RAW`.

## 1.4 Formato `x-in-scope` no JSON Schema

Sonda: `probes/schema_scope.py`, com `jsonschema` e o `Draft202012Validator`. O formato é registrado num `FormatChecker` criado por Run, com o CIDR dele. Com o escopo `192.168.10.0/24`:

- `192.168.10.15` e a rede `192.168.10.32/28` passam;
- `10.0.0.5`, a rede maior `192.168.0.0/16` e `nao-e-ip` são recusados, cada um com o caminho do campo (`targets/1/address`, …).

**Achado: sem o `format_checker`, o `jsonschema` ignora o formato em silêncio** e aceita o plano inteiro. Por isso o motor monta o validador sempre com o verificador do Run, e um teste confere que um alvo fora do escopo é recusado.

**Decisão (D7): mantida.**

## Implementação da saída controlada (grupo 5)

- **Furo encontrado ao detalhar o D8: o IP do host na rede interna.** Toda rede bridge do Docker dá ao host um IP no bridge (o gateway). Pela camada 2, o sandbox alcançaria esse IP direto, sem passar pela saída, e com ele qualquer serviço da máquina que escute em `0.0.0.0`. A sonda 1.3 não testou esse caminho. A rede interna passou a ser criada com `com.docker.network.bridge.inhibit_ipv4=true`, sem IP do host. Por isso a API do OpenCode chega ao sandbox por uma porta publicada na saída, com DNAT, e os IPs da rede interna são fixos.
- **`flush ruleset` apagava o DNS do container.** O Docker põe no container as regras do DNS interno (`127.0.0.11`, tabela `ip nat`). A primeira carga das regras da saída as apagava, e uma recarga não resolvia mais `litellm`. A carga agora troca só as tabelas `inet orcstrator` e `ip orcstrator_nat`.
- **Testes** (`tests/integration/test_flow_sandbox.py`, Docker e gateway de verdade, `mock-model`). Uma "LAN" de teste fica numa rede do Docker ligada à saída e tirada das exclusões, com o escopo `10.239.0.0/28`. Os testes conferem:
  - o alvo dentro do escopo alcançável, e o host fora do escopo, a internet e a máquina bloqueados (pelo gateway da LAN e por todos os IPv4 dela);
  - a própria saída bloqueada, e o LiteLLM respondendo pela saída (`/health/liveliness` 200);
  - a rota impossível de trocar por um processo no netns do sandbox sem capacidades;
  - o fluxo sem escopo bloqueado para a LAN;
  - a saída removida à mão recriada com o mesmo CIDR, e o dono do netns perdido virando erro com a causa;
  - nada sobrando depois da remoção e da limpeza.

  Os 9 passaram, e os 5 testes do sandbox da frente continuam passando.

## Implementação do motor, do servidor e do recon (grupos 6 a 9)

- **`loop.iteration` entrou nas expressões.** Sem a volta atual, a 2ª volta de um `repeatUntil` gravava nos mesmos arquivos da 1ª, e a conferência por arquivo aceitaria a saída velha. A spec `flow-definition` e o D3 ganharam a variável, válida só dentro de um `repeatUntil`. O motor também apaga o arquivo de saída antes do primeiro envio de cada instância (D7).
- **Ordem dentro de um bloco.** As tarefas de um bloco rodam uma de cada vez, na ordem topológica das dependências. A spec permite, mas não exige, rodar tarefas independentes ao mesmo tempo, e o paralelismo fica nos ramos do `forEach`. Com isso, cada nó tem uma saída condicional só (seguir, falha ou fim), e o desenho continua legível.
- **Portão que refaz uma tarefa** (`effect: {rerun: plan}`). A tarefa refeita continua na mesma sessão e recebe os campos da ação como orientação. A saída anterior fica em `<arquivo>.previous`. As tarefas entre ela e o portão não são refeitas: as saídas delas continuam válidas.
- **O `recursion_limit` padrão do LangGraph (25 passos por chamada) é pouco para um fluxo com laços.** O grafo compilado sai com 10.000.
- **Cadastro do exemplo na subida.** O servidor cadastra o `network-recon` e os dois agentes no catálogo quando nenhuma versão deles existe, e nunca sobrescreve. O `factory serve init` tenta o mesmo se o banco já estiver no ar.
- **`FACTORY_MODEL_MODE=mock-model` vale para os fluxos**, como para a frente: todo agente passa a usar o modelo falso. O modelo falso não grava arquivo, então o Run para na decisão de falha da primeira tarefa. Isso basta para conferir o encanamento (sonda `probes/flow_e2e.py mock`).
- **Redes de laboratório** (`FACTORY_FLOW_LAB_NETWORKS`). São redes do Docker que a saída também alcança, tiradas das exclusões. Ficam gravadas no plano da saída, para a recriação religá-las. Servem para testar o recon sem a rede de verdade.
- **Defeito encontrado na sonda de ponta a ponta: a rota padrão da saída mudava com a rede de laboratório.** O Docker escolhe o gateway padrão de um container com várias redes também pela ordem dos nomes, e `orcfactory-lab` vem antes de `orcfactory-net`. Com a rota padrão na rede de laboratório, o Docker passou a entregar a porta publicada da saída por ela, com outro endereço de origem, e a regra que só aceita a API vinda do gateway da `orcfactory-net` descartava a conexão. O sandbox subia, mas o provisionamento expirava. A LAN dos testes de integração se chamava `orcfactory-test-lan`, que vem depois, e não pegou o caso. Agora as redes de laboratório são ligadas com `--gw-priority -100`, e a LAN do teste passou a se chamar `orcfactory-lab-test`, para cobrir isso.
- **Registro da saída.** Dois conjuntos dinâmicos do `nftables` guardam os destinos de conexões novas aceitas (`contacted`) e bloqueadas (`blocked`). O fim do Run os lê antes de remover a saída, grava `egress-registro.json` e os mostra no relatório.

## Cenários das specs e onde são conferidos (tarefa 10.3)

Os cenários das oito specs da change foram conferidos um a um contra os testes por uma leitura independente: um subagente sem acesso ao que eu achava coberto, que leu os testes, as asserções e o código. A maioria tem teste que monta o QUANDO e afirma todos os ENTÃO.

Lacunas fechadas depois da leitura, com teste novo:
- `abort` numa falha de ramos termina em "abortada", com as saídas já gravadas na pasta da execução e a causa no `report.md`;
- o provisionamento recusado termina em "falha", com a causa, sem nada enviado ao agente;
- a causa do `abort` aparece no `report.md`;
- a saída controlada que não pode ser recriada vira decisão de falha de tarefa com a causa, sem envio;
- o início de um template responde antes do provisionamento (provisionamento segurado no teste);
- a imagem do recon não instala ferramenta de exploração (conferência estática do `Dockerfile.recon`);
- no sandbox de verdade: a imagem do container é a do template, a pasta de trabalho fica na pasta da execução, e cada chave tem o orçamento declarado no agente;
- o registro da saída sobrevive à reabertura do sandbox, que cada tarefa faz.

| Capacidade | Onde são conferidos |
|---|---|
| `flow-definition` | `tests/flows/test_definition.py`; versões em `tests/server/test_catalog.py` |
| `flow-execution` | `tests/flows/test_execution.py` (motor com dependências falsas) e `tests/server/test_flow_api.py` (servidor) |
| `flow-catalog` | `tests/server/test_catalog.py` e `tests/server/test_flow_api.py` |
| `sandbox-network-scope` | `tests/integration/test_flow_sandbox.py` (Docker e gateway de verdade); contagem em `tests/server/test_catalog.py` e no painel |
| `network-recon-flow` | `tests/flows/test_recon.py` e o cadastro em `tests/server/test_catalog.py` |
| `run-server`, `operator-panel`, `agent-sandbox` (delta) | `tests/server/test_flow_api.py`, `panel/src/components/flows.test.tsx` e `tests/integration/test_flow_sandbox.py` |

O que continua sem teste automatizado, por depender de ambiente:
- **A varredura com o modelo real** (achado com evidência, 2ª volta só com o que faltou, alvo não alcançado no relatório): coberta pelas sondas `flow_e2e.py real` e `flow_panel.py`, no laboratório, e pela tarefa 10.2, na rede do usuário.
- **O caminho real de remoção depois de "concluída"** (`RealFlowDeps.teardown` → `cleanup_run`): coberto pelas sondas, que conferem que não sobra container, rede nem chave.
- **O servidor retomando um Run em pausa e recriando a saída antes da tarefa:** coberto em partes, pelo `attach` (integração) e pela retomada do motor (dependências falsas), mas não juntos, num reinício do servidor com agente real.

## Run real no laboratório, pelo servidor e pelo painel (tarefa 10.1), em 29/11/2026

Sondas: `probes/flow_e2e.py` (pela API) e `probes/flow_panel.py` (no navegador, Chrome sem janela, perfil descartável).

**Montagem:**
- o servidor de execuções de verdade (`build_context`), num banco novo, com o emissor OIDC falso dos testes para o login, e as dependências reais dos fluxos (Docker, OpenCode, gateway);
- o laboratório é uma rede do Docker (`FACTORY_FLOW_LAB_NETWORKS`) com três alvos com servidores HTTP dentro do escopo `10.240.0.0/25` (`.10`, `.11`, `.12`) e um host fora dele (`.200`);
- os aliases `recon-*` ainda não estão no gateway em uso (aplicá-los exige `factory gateway restart` no checkout principal), por isso os dois agentes ganharam uma versão nova com `factory-dev`, como faria o painel;
- o `mock-model` não serve aqui: ele não grava o `plan.json`, e o Run para na falha da primeira tarefa (sonda `flow_e2e.py mock`, que confere o encanamento).

**Pela API** (duas rodadas, cerca de 4 min e US$ 0,04 a 0,05 cada):
- o plano propôs os três alvos, e o portão mostrou o escopo efetivo ("128 endereços", só `10.240.0.1` bloqueado dentro dele);
- `ana` aprovou e, com um ramo concluído e dois em andamento, interrompeu a etapa. Os dois ramos pararam como "interrompidos", e a decisão mostrou "1 de 3 concluídos";
- com `continue-without`, a consolidação marcou o inventário como incompleto, e a 2ª volta varreu de novo os pontos que faltavam. O Run terminou em "concluída";
- o relatório traz os três hosts com as portas certas (`.10`: 8080 e 9090; `.11`: 8080; `.12`: 8000), cada uma com a linha de evidência do `nmap`, as duas decisões de `ana`, os ramos deixados de fora e o gasto por agente;
- **registro da saída:** os destinos contatados ficaram todos dentro de `10.240.0.0/25` (a descoberta de hosts tocou a faixa), e o único bloqueado foi `10.240.0.1`, a máquina. O host `.200`, fora do escopo, não recebeu nenhuma conexão (log vazio);
- não sobrou container, rede nem chave virtual do Run.

**No painel** (US$ 0,023, 3,5 min):
- o login passou pelo emissor falso;
- **Nova execução → network-recon** mostrou o formulário gerado, com "10.240.0.0/25: 128 endereços · bloqueados mesmo dentro dele: 10.240.0.1/32";
- o portão apareceu em 16 s ("Portão — Approve the reconnaissance plan", com o plano e o escopo de rede), e a aprovação foi feita pelo formulário;
- o nó `scan.ramo` mostrou a contagem de ramos ("0 de 3 concluídos") durante a varredura, com o progresso por instância ao vivo, e o relatório apareceu com a execução "concluída";
- a lista mostrou "network-recon v1 · escopo 10.240.0.0/25 · ana", e as telas de template (desenho e YAML) e de agente (histórico com v2 por ana e v1 por orcstrator) abriram;
- a página só pediu a própria origem e, na navegação do login, o emissor.

Capturas em `probes/out/panel_*.png`.

**Defeitos encontrados pelas sondas e corrigidos:**
- a rota padrão da saída ia para a rede de laboratório (descrito acima, na implementação);
- o registro da saída era zerado a cada tarefa: cada tarefa reabre o sandbox, e a reabertura recarregava as regras. A carga agora não refaz regras que já valem com o mesmo LiteLLM;
- o resumo do escopo no portão listava a rede de laboratório como bloqueada, e não estava;
- o planejador propunha técnicas que o scanner não pode usar (SYN, UDP). O prompt do plano agora as limita às permitidas.
