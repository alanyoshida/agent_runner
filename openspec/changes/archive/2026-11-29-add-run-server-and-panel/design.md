# Design

## Context

Motivação e recorte: ver `proposal.md`. O que existe hoje e condiciona o desenho:

- **O grafo já aceita um checkpointer de fora.** `build_graph(deps, checkpointer=...)` em `graph/build.py`. O `langgraph dev` injeta o dele; o servidor novo injeta o de Postgres. A topologia não muda.
- **Os nós são síncronos e longos.** O `dev_acompanhar` bloqueia até 30 minutos dentro de `SessionDriver.follow`, que já tem um laço com relógio e um ponto onde aborta a sessão por tempo esgotado.
- **Os nós são idempotentes por desenho.** Envio com chave única, resposta só se a pergunta ainda está pendente, commit sem alteração não commita. Reexecutar um nó depois de uma queda é seguro, e o `FakeServer` dos testes conta os envios para provar isso.
- **O progresso já sai pelo `get_stream_writer`**, com `etapa` e `tipo` (`texto`, `ferramenta`, `tokens`).
- **As interrupções já têm forma fixa** (`tipo`, `contexto`, `respostas_aceitas`, `exemplo`), mas `respostas_aceitas` é texto para uma pessoa ler.
- **O `langgraph` 1.2.24 instalado traz `langgraph.stream`**, com `stream_events(version="v3")` e os tipos do `langchain_protocol` (ambos MIT). A documentação da função marca a versão 3 como experimental. O `langgraph_api`, que serve o `langgraph dev`, é Elastic 2.0 e não entra no servidor novo.
- **O Agent Protocol 0.1.6 tem duas partes:** REST (agentes, threads, execuções, store) e um protocolo de streaming por thread, com comandos e eventos. A retomada de uma interrupção só existe na segunda. A API que o README usa hoje (`/threads/{id}/runs/wait` com `command.resume`) é do LangGraph Platform e não faz parte do protocolo.
- **O compose tem um Postgres**, mas ele é do LiteLLM, fica numa rede sem os sandboxes e não tem porta no host.

```
navegador (painel)        scripts (Bearer)
       |  cookie                 |
       v                         v
+---------------------------------------------------+
| factory serve  (FastAPI)                          |
|  autenticacao OIDC  -->  Keycloak                 |
|  Agent Protocol: comandos, eventos, threads       |
|  /api: pendencias, repositorios, desenho, eu      |
|  executor: uma thread por execucao                |
|  registro de eventos com sequencia                |
+---------------------------------------------------+
       |                 |                  |
   Postgres        grafo da frente     arquivos do painel
 (checkpoints,     (build_graph)        (panel/dist)
  threads, runs,         |
  eventos, sessoes)      v
                 sandbox OpenCode + gateway LiteLLM
```

## Goals / Non-Goals

**Goals:**

- Operar a frente atual de ponta a ponta sem o Studio e sem o `langgraph dev`.
- Manter as garantias já medidas: pausa sem remover o sandbox, retomada depois de reinício e nenhum comando reenviado.
- Deixar o painel dependente só do recorte do protocolo e de poucos endpoints próprios, para que o formato de fluxos e o canvas entrem depois sem trocar o servidor.
- Falhar fechado na autenticação: erro de configuração impede a subida, nunca abre o servidor.

**Non-Goals:**

- Conformidade completa com o Agent Protocol. Ficam de fora: store, execuções sem thread, WebSocket, canal `messages`, `input.inject`, cópia e bifurcação de thread.
- Mais de uma instância do servidor sobre o mesmo banco.
- Renovação de token, logout iniciado pelo Keycloak e gestão de usuários.
- Navegar pelos arquivos do workspace no painel. O contexto das interrupções já traz a proposal e as specs.
- Limite de requisições e permissão por cliente.

## Decisions

### D1. Onde o código mora

O servidor é um subpacote, `factory/src/factory/server/`, e sobe com `factory serve`. O painel fica em `factory/panel/` e é construído para `factory/panel/dist`, que o servidor entrega como arquivos estáticos na raiz.

Um projeto Python separado foi descartado: o servidor importa o grafo, as dependências reais e os fakes dos testes, e separar agora só criaria uma fronteira de versão entre dois pacotes que mudam juntos.

O framework é FastAPI com uvicorn. O protocolo é HTTP com SSE, e o FastAPI dá validação de entrada e injeção de dependência para a autenticação sem código próprio.

### D2. Recorte do Agent Protocol

| Rota | Uso |
|---|---|
| `POST /threads` | cria a thread de uma frente |
| `GET /threads/{id}` | estado e situação da thread |
| `POST /threads/search` | lista de execuções, com filtro por situação |
| `POST /threads/{id}/commands` | `run.start`, `input.respond`, `state.get` |
| `POST /threads/{id}/stream` | fluxo de eventos por SSE, com `channels` e `since` |
| `POST /runs/{id}/cancel` | interromper a etapa em andamento (D7) |
| `POST /agents/search`, `GET /agents/{id}` | lista os grafos servidos; hoje só `frente` |

Uma thread é uma frente. O `run_id` da frente continua derivado do identificador da thread, como `make_run_id` já faz.

Desvios deliberados em relação ao protocolo:

- **Uma execução ativa por thread.** `run.start` numa thread ocupada é recusado. O protocolo permitiria injetar entrada num grafo em andamento, e a frente não tem uso para isso.
- **`run.start` não retoma interrupção.** Numa thread interrompida, só `input.respond` com o `interrupt_id` é aceito. O protocolo deixa o `run.start` retomar com o valor dado, mas isso fica ambíguo quando houver mais de uma interrupção pendente, que é o caso dos ramos paralelos previstos para depois.

O que o protocolo não cobre fica sob `/api`, fora do espaço de nomes dele:

- `GET /api/me`: a pessoa logada.
- `GET /api/pending`: as interrupções pendentes de todas as threads.
- `GET /api/repos`: os repositórios cadastrados.
- `GET /api/agents/{id}/graph`: nós e arestas do grafo compilado, para o desenho.
- `GET /api/threads/{id}/report`: o `report.md` da frente encerrada. O nome do arquivo é fixo; a rota não aceita caminho.

A versão da especificação e a do `langchain_protocol` ficam fixadas, e o servidor declara em `GET /agents/{id}` o que não suporta.

Dois pontos fechados na implementação:

- **Nomes de campo em `snake_case`.** O `langchain_protocol` instalado usa `interrupt_id` e `event_id` no fio, e o servidor segue. Na entrada, `interruptId` também é aceito.
- **Thread em erro.** Uma exceção num nó deixa a thread em `error`, com o sandbox de pé. `run.start` sem `input` retoma do último checkpoint; com `input`, é recusado. Sem isso, uma falha passageira (o gateway fora durante a pré-revisão, por exemplo) prenderia a frente e a vaga dela no limite.

### D3. Eventos: tradução, registro e reconexão

Os eventos seguem o envelope do protocolo: `type`, `seq`, `method` e `params` com `namespace` e `timestamp`. O servidor entrega quatro canais:

- `lifecycle`: situação da execução (iniciada, rodando, concluída, falhou, interrompida).
- `tasks`: início e fim de cada nó do grafo. É daqui que o painel pinta o desenho.
- `custom`: o que os nós publicam pelo `get_stream_writer`.
- `input`: `input.requested` quando a execução para numa interrupção e `input.answered` quando uma resposta é aceita para processamento.

A biblioteca não emite os eventos de `input`. O servidor os deriva das interrupções que a execução devolve ao parar, e cada uma vira uma linha numa tabela `interrupts`, que também alimenta `/api/pending`.

Há duas formas de obter os demais eventos, e a verificação 1.1 escolhe:

- **A:** `stream_events(version="v3")`, que já entrega o envelope e o `lifecycle`.
- **B:** `stream(stream_mode=["tasks", "custom", "values"])`, com o envelope montado pelo servidor.

A forma A só é adotada se entregar os quatro tipos de informação para o grafo da frente, rodando de forma síncrona numa thread, sem transformadores próprios. O código do servidor isola essa escolha atrás de uma função que recebe o grafo e devolve eventos do protocolo, de modo que trocar A por B não afeta o resto.

**Resultado da verificação 1.1: forma B.** A forma A não trouxe início e fim de nó no fluxo de eventos, e o `lifecycle` dela só cobre subgrafos, que a frente não tem. O servidor monta o envelope e o `lifecycle` da execução. Medidas em `factory/NOTES.md`.

Cada evento é gravado em Postgres com um `seq` crescente por thread antes de ser entregue aos assinantes. A reconexão com `since` relê do banco e depois passa para a entrega ao vivo. Gravar antes de entregar custa uma escrita por evento, mas é o que permite reabrir o painel no meio de uma etapa e ver o que aconteceu, inclusive depois de um reinício do servidor. Eventos de `custom` do tipo `texto` já chegam cortados em 500 caracteres pelo driver, então o volume por etapa é limitado.

Os eventos de uma thread são apagados depois de um prazo configurável a partir do encerramento da frente. O estado e o relatório não dependem deles.

### D4. Execução: uma thread por execução

O executor é um `ThreadPoolExecutor`. Cada execução roda o grafo de forma síncrona numa thread própria e empurra os eventos para o laço assíncrono do servidor.

Rodar o grafo no laço assíncrono foi descartado: os nós são síncronos e bloqueiam por dezenas de minutos, e o LangGraph os mandaria para o pool padrão de threads, cujo tamanho passaria a limitar o servidor de forma implícita. Com o executor próprio, o limite é explícito e é o mesmo de D8.

Na implementação, cada execução ganha uma thread `daemon` própria, em vez de um `ThreadPoolExecutor`. O teto continua sendo o de D8, aplicado no banco ao iniciar a frente. Com threads comuns do pool, parar o servidor esperaria o fim de uma etapa de até 30 minutos; com `daemon`, o processo sai na hora, a execução fica marcada como em andamento e é retomada na subida seguinte (D6).

O limite de 24 horas é conferido a cada evento da execução. Uma etapa presa não passa dele, porque cada etapa já tem o próprio limite de tempo ativo.

O limite de tempo de uma execução continua em 24 horas, o valor que o `langgraph.json` já usa. O tempo em pausa não conta, porque uma interrupção encerra a execução; a seguinte começa com a resposta.

### D5. Persistência

Tudo fica num Postgres próprio do servidor, um serviço novo no compose com porta em `127.0.0.1`. Usar o banco do LiteLLM foi descartado para que as credenciais do gateway e as do servidor não se misturem.

- **Checkpoints:** `PostgresSaver` síncrono, de `langgraph-checkpoint-postgres`.
- **Tabelas próprias:** `threads` (situação, metadados, quem criou), `runs` (tipo, situação, quem iniciou, erro), `events` (D3), `interrupts` (payload, quem respondeu, quando) e `sessions` (D9).
- **Esquema:** arquivos SQL numerados, aplicados na subida dentro de uma transação.
- **Uma instância só:** o servidor pega uma trava consultiva do Postgres ao subir e recusa iniciar se outra instância já a tiver. Sem isso, duas instâncias retomariam as mesmas execuções.

A senha do banco e a chave das sessões são geradas em `factory/.secrets.env` por `factory serve init`, que acrescenta só as chaves que faltam e não toca nas existentes. O `init_secrets` atual sai sem fazer nada quando o arquivo já existe, e quem já tem a fábrica instalada ficaria sem os segredos novos.

### D6. Retomada ao subir

Ao subir, o servidor procura as execuções marcadas como em andamento e as retoma do último checkpoint, chamando o grafo sem entrada nova. O nó que estava no meio é reexecutado, e a idempotência dos nós garante que nada é reenviado.

Uma execução retomada mantém o autor original. A verificação 1.3 confirma o comportamento com o `FakeServer`.

**Resultado da verificação 1.3: o grafo roda com `durability="sync"`.** Com o padrão `async`, a morte do processo perdeu os checkpoints de dois nós já concluídos, e a retomada os refez. O resultado final saiu certo, pela idempotência dos nós, mas o estado lido depois da queda não correspondia ao que tinha acontecido. Com `sync`, a retomada começa no nó que morreu.

A retomada olha o checkpoint antes de decidir a entrada: a entrada inicial só é reenviada se não há checkpoint, e a resposta a uma interrupção só é reentregue se ela ainda está pendente no grafo. Nos outros casos o grafo continua sem entrada nova.

Uma resposta recusada pela frente gera uma interrupção com **outro identificador** (medido: o identificador inclui a posição da chamada dentro do nó). A interrupção antiga fica como respondida, e a nova entra como pendente.

### D7. Interromper uma etapa

Threads do Python não podem ser mortas, então a interrupção é cooperativa:

1. `POST /runs/{id}/cancel` marca um pedido de parada num registro em memória, por thread.
2. O `SessionDriver.follow` recebe uma função `should_stop` e a consulta no mesmo laço em que já confere o tempo esgotado. Com o pedido ativo, ele aborta a sessão do OpenCode e devolve um resultado novo, `interrompida`.
3. O nó trata `interrompida` como trata `erro` ou `tempo_esgotado`: grava a falha, e o grafo vai para `humano_falha`.

Assim o botão de parar não cria um estado final novo. A pessoa cai na decisão que já existe, "tentar de novo" ou "abandonar", e a remoção do sandbox continua acontecendo só em `encerrar`.

A alternativa de abandonar a frente direto foi descartada porque tira da pessoa a opção de corrigir o rumo com uma orientação. Cancelar a execução pelo mecanismo do LangGraph também foi descartado, porque só age entre nós e esperaria o fim da etapa.

Um pedido de parada se perde se o servidor reiniciar antes de o nó consultá-lo. A execução é retomada normalmente, e o pedido precisa ser refeito.

Fora de uma etapa do agente não há o que interromper: os outros nós são curtos. O pedido é recusado se a thread não tem execução ativa.

### D8. Repositórios cadastrados e limite de frentes

**Repositórios.** Um arquivo `factory/repos.toml`, fora do git, mapeia nome para caminho. No `run.start`, o campo `repositorio` da entrada é um nome desse arquivo; o servidor troca pelo caminho antes de chamar o grafo. A entrada do grafo continua sendo um caminho, então a spec da frente não muda nesse ponto e o `langgraph dev` segue aceitando caminho livre em uso local.

Aceitar caminho livre no servidor foi descartado: qualquer pessoa logada apontaria para qualquer repositório da máquina, e a entrega grava uma branch nele.

**Limite.** O sandbox vive durante as pausas, então o recurso é consumido por frente não encerrada, não por execução em andamento. O teto vale para threads sem estado final. Iniciar uma frente acima do teto é recusado com a contagem atual; responder a uma frente existente nunca é recusado. Uma fila fica para depois.

### D9. Autenticação

- **Painel:** Authorization Code com PKCE, com o servidor como cliente confidencial. Depois do retorno do Keycloak, o servidor cria uma sessão em Postgres e entrega um cookie `HttpOnly` e `SameSite=Lax`, com `Secure` quando o endereço público é `https`. O token nunca chega ao navegador.
- **Scripts:** `Authorization: Bearer` com um token de acesso do mesmo realm. O servidor valida assinatura, emissor, audiência e validade com as chaves públicas do realm, que ficam em cache.
- **Autorização:** nos dois caminhos, o token precisa trazer um papel de cliente configurável, `factory-operator` por padrão. Há uma permissão só: quem tem o papel vê e opera tudo.
- **Requisições que alteram estado com cookie** exigem um cabeçalho próprio, que um formulário de outro site não consegue enviar. Com `Bearer` isso não se aplica.
- **Rotas abertas:** só a de saúde e as do fluxo de login. Todo o resto, inclusive o fluxo de eventos e os arquivos do painel, exige identidade. Não há tela de entrada nossa: um navegador sem sessão que pede a raiz é levado direto ao Keycloak.

**Falhar fechado.** Não existe modo sem autenticação. Sem endereço do realm, cliente ou segredo, ou se o documento de descoberta do realm não puder ser lido, o servidor termina com erro. Os testes trocam o autenticador por código, com um emissor falso que assina tokens com uma chave local; não há variável de ambiente que desligue a checagem.

**Rede.** O servidor escuta em `127.0.0.1` por padrão, e a exposição é feita por um proxy com TLS na mesma máquina. Escutar em outro endereço exige uma opção explícita, e o servidor recusa subir com endereço público `http` que não seja de loopback.

A biblioteca de OIDC é a Authlib. Um proxy de autenticação na frente foi descartado como única camada porque o servidor precisa da identidade para registrar quem decidiu, e confiar num cabeçalho só é seguro se nada mais alcançar o servidor.

A verificação 1.5 mostrou que o log de acesso do uvicorn grava a URL de retorno do login com o código de autorização. O servidor tira a query dessa rota do log de acesso.

Dois achados da implementação, no mesmo assunto:

- A Authlib registra o `code_verifier` do PKCE em nível DEBUG, e os clientes HTTP registram a URL de cada requisição. O servidor mantém esses loggers em WARNING.
- A Authlib usa o `httpx2` quando ele está instalado, e não o `httpx`. Por isso os testes não trocam o transporte: o emissor falso é um servidor HTTP de verdade em loopback, e o código de rede exercitado é o da produção.

Sair do painel encerra a sessão do servidor. A resposta traz também o endereço de saída do Keycloak, para o painel encerrar a sessão do provedor; sem isso, abrir o painel de novo entraria direto.

O segredo do cliente vem do Keycloak e fica em `factory/.env`, junto da chave do provedor. A fábrica não opera o Keycloak; para desenvolvimento, o compose ganha um perfil opcional com um Keycloak e um realm de exemplo.

### D10. Autoria das decisões

O servidor põe a identidade em `configurable.operador` da execução que carrega a resposta. Os nós `humano_*` leem esse valor e acrescentam `autor` e `quando` à entrada de `historico` que já gravam. Como o LangGraph reexecuta o nó inteiro ao retomar, o nó vê a configuração da execução que trouxe a resposta, que é a da pessoa que respondeu.

Embrulhar a resposta com o autor foi descartado porque mudaria o formato que as interrupções aceitam, e os testes e o uso por `curl` dependem dele.

Sem `operador`, como no `langgraph dev`, o autor é gravado como `local`.

### D11. Interrupções com forma de formulário

Cada interrupção ganha um campo `acoes`, uma lista em que cada item tem `id`, `rotulo` e `campos`. Cada campo tem `nome`, `tipo` (`texto`, `escolha` ou `multipla`), `obrigatorio` e, quando couber, `opcoes`.

- `aprovacao_specs`, `revisao_esgotada` e `falha_etapa`: uma ação por decisão, com o campo `orientacao` onde ele existe.
- `pergunta`: uma ação `responder`, com um campo por pergunta escalada, as opções do agente e a indicação de que aceita texto livre.

O formato da resposta não muda. O painel monta a resposta que os nós já validam, e `respostas_aceitas` e `exemplo` continuam para quem usa a API direto. A validação segue no servidor, pelo `ask`; o painel não é confiável.

Para o painel montar a resposta sem conhecer o tipo da decisão, cada ação declara também `resposta`, a parte fixa (por exemplo `{"decisao": "ajustar"}`), e, nas perguntas, `campos_em`, a chave sob a qual os campos vão como lista. A regra é uma só: a resposta é `resposta` mais os campos preenchidos, cada um sob o próprio nome ou, com `campos_em`, todos numa lista na ordem.

### D12. Painel

React com Vite e TypeScript, e React Flow para o desenho. O canvas de edição, previsto para depois, usa a mesma biblioteca.

- **Execuções:** vem de `POST /threads/search`.
- **Pendências:** vem de `GET /api/pending`.
- **Execução:** o desenho vem de `GET /api/agents/{id}/graph`; o estado de cada nó, do canal `tasks`; o progresso, do canal `custom`; o formulário, de `input.requested` e do campo `acoes`.

O painel abre o fluxo de eventos com `since` igual ao último `seq` que recebeu. Ao abrir uma execução do zero, pede desde o início.

O fluxo de eventos do protocolo é por thread, então as duas listas não têm um fluxo próprio. Elas consultam o servidor de novo a cada poucos segundos. Um fluxo global de eventos foi descartado por ficar fora do protocolo e por não ser necessário com poucas dezenas de frentes.

Todos os recursos do painel são empacotados. O servidor envia uma política de segurança de conteúdo que só permite a própria origem, e isso torna "nada de terceiros" verificável por teste.

Se `panel/dist` não existir, o servidor sobe e a raiz mostra como construir o painel. A API funciona sem ele.

No desenho, um nó para onde quase todos apontam (`encerrar`, `humano_falha`) entra no cálculo do layout só com uma das arestas de chegada; as outras são desenhadas apagadas. Sem isso, essas arestas dominavam o layout e escondiam o caminho principal.

### D13. Convivência com o `langgraph dev`

O `langgraph.json`, o `graph = build_graph()` do módulo e a dependência `langgraph-cli[inmem]` ficam. Os dois servidores usam bancos diferentes, então uma frente iniciada num não continua no outro.

### D14. Verificações antes da implementação

Como na change anterior, o primeiro grupo de tarefas mede o que decide o desenho e registra em `factory/NOTES.md`:

| Nº | Pergunta | Se falhar |
|---|---|---|
| 1.1 | A forma A de D3 entrega início e fim de nó, `custom`, situação da execução e as interrupções? | Forma B |
| 1.2 | O `PostgresSaver` com Python 3.14 mantém uma interrupção entre dois processos? | Parar e decidir com o usuário |
| 1.3 | Uma queda no meio do `dev_acompanhar`, seguida da retomada de D6, deixa um envio só? | Parar e decidir com o usuário |
| 1.4 | O `should_stop` de D7 encerra um acompanhamento longo em poucos segundos? | Rever D7 |
| 1.5 | O fluxo de eventos autenticado por cookie atravessa um proxy sem atraso, e a Authlib funciona no 3.14? | Trocar a biblioteca ou ajustar o proxy |

## Risks / Trade-offs

- **O Agent Protocol está na versão 0.1.6 e o streaming ainda muda** → Versão fixada, recorte pequeno e desvios documentados em D2. O painel é o único cliente.
- **`stream_events(version="v3")` é experimental** → A escolha fica isolada atrás de uma função, a forma B usa a API estável, e o `langgraph` já está fixado em `>=1.2,<1.3`.
- **Uma instância só** → A trava de D5 evita o dano de duas instâncias. Alta disponibilidade não é objetivo agora.
- **Pedido de parada em memória** → Um reinício o perde, e a pessoa refaz. Persistir o pedido foi considerado e adiado.
- **Gravar cada evento em Postgres** → Uma escrita por evento. O volume por etapa é limitado, e os eventos expiram.
- **Node entra no repositório** → Só para construir o painel. Os testes do servidor e a API não dependem dele.
- **O servidor concentra poder** → Ele tem a chave mestra do gateway e cria containers. Por isso não há modo sem autenticação, o padrão é escutar em loopback e os repositórios são cadastrados.
- **Sessão sem renovação** → A pessoa loga de novo quando a sessão expira. Uma pendência respondida com a sessão expirada falha sem efeito e pode ser reenviada.
- **Tirar o papel de alguém no Keycloak não derruba a sessão aberta** → A sessão tem prazo curto, e apagar a linha em `sessions` encerra na hora.

## Migration Plan

A change só acrescenta. Quem usa o `langgraph dev` continua igual.

1. `factory serve init` gera os segredos que faltam.
2. `factory gateway up` passa a subir também o Postgres do servidor.
3. Criar o cliente e o papel no Keycloak e preencher as três variáveis em `factory/.env`.
4. Cadastrar os repositórios em `factory/repos.toml`.
5. Construir o painel e subir com `factory serve`.

Para voltar atrás, basta parar o `factory serve`. As frentes iniciadas nele ficam no banco dele e não aparecem no `langgraph dev`.

## Open Questions

- **Prazo de retenção dos eventos.** O padrão proposto é 30 dias depois do encerramento da frente; o valor é configurável e pode ser ajustado com o uso.
- **Quem hospeda o Keycloak do time.** O servidor só precisa do endereço do realm, então isso não muda o que é construído.
- **Separação por cliente.** Fica para a change de engajamentos. A autoria gravada em cada decisão já dá a trilha para apertar depois.
