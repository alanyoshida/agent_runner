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
