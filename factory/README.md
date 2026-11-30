# factory

Fábrica de software v0. Uma **frente de trabalho** é um grafo LangGraph que leva um item de roadmap a uma branch pronta para integrar. O caminho é este:

1. Dev propose.
2. O Agente de Produto responde às perguntas do Dev e faz a pré-revisão.
3. Você aprova as specs.
4. Dev apply.
5. O Revisor híbrido revisa, em até 3 voltas.

O agente (OpenCode) trabalha num sandbox Docker e acessa o modelo pelo gateway LiteLLM, com uma chave virtual por papel. Você acompanha e responde pela interface local (`factory ui`): grafo ao vivo, chat de cada agente e um formulário para cada pausa.

O planejamento está nas changes arquivadas [`add-front-graph`](../openspec/changes/archive/2026-11-28-add-front-graph/) e [`add-local-ui`](../openspec/changes/archive/2026-11-29-add-local-ui/). As verificações que decidiram o desenho ficam em [`NOTES.md`](NOTES.md).

## Preparar

Você precisa de Docker com Compose, `uv` e uma chave de provedor de LLM.

1. Crie a configuração do provedor. Ela fica fora do git.

   ```bash
   cp factory/.env.example factory/.env
   ```

   Preencha `LLM_PROVIDER_MODEL`, `LLM_PROVIDER_API_KEY`, `LLM_PROVIDER_API_BASE` (se precisar) e os preços `LLM_*_COST_PER_TOKEN`. Os preços são obrigatórios quando o LiteLLM não conhece o modelo: sem preço, o gasto fica zero, o orçamento não corta nada e a frente recusa provisionar. Para modelos do OpenRouter, o preço está no campo `pricing` de `https://openrouter.ai/api/v1/models`.

   Para dar outro modelo a um papel, preencha `LLM_DEV_*`, `LLM_REVIEW_*` ou `LLM_PRODUCT_*`. Vazios, esses campos usam o modelo e o preço do provedor.

2. Gere os segredos locais e suba o gateway:

   ```bash
   uv run --project factory factory gateway init
   ```

   ```bash
   uv run --project factory factory gateway up
   ```

   O `init` cria `factory/.secrets.env` (chave mestra do gateway e senha do banco, com permissão 600) e, se o arquivo já existir, só acrescenta o que faltar. Recriar o `.env` a partir do exemplo não mexe nos segredos.

   Depois de alterar o `.env`, recrie o LiteLLM:

   ```bash
   uv run --project factory factory gateway restart
   ```

   O gateway da fábrica é o projeto compose `orcfactory`, na porta `127.0.0.1:4410`. Ele convive com o do spike (`orcspike`, porta 4400). Para parar o do spike sem apagar o banco dele:

   ```bash
   docker compose -p orcspike stop
   ```

3. Construa a imagem do agente:

   ```bash
   docker build -t orcfactory-agent:0.1 -f factory/docker/Dockerfile.agent factory/docker
   ```

4. Construa a interface local. Isso só é preciso uma vez, e de novo quando `factory/ui` mudar. Precisa de Node 24 e npm.

   ```bash
   npm --prefix factory/ui ci
   ```

   ```bash
   npm --prefix factory/ui run build
   ```

5. Confira tudo:

   ```bash
   uv run --project factory factory doctor
   ```

   O `doctor` checa a saúde do gateway, o preço de cada alias (`factory-dev`, `factory-review` e `factory-product`) e a imagem do agente. Se faltar preço, ele diz quais variáveis preencher.

## Rodar uma frente

1. Tenha um repositório-alvo: um repositório git local, com pelo menos um commit e com OpenSpec inicializado (`openspec init`). Para testar, crie uma cópia do repositório de exemplo:

   ```bash
   uv run --project factory factory toy-repo /tmp/alvo-todo
   ```

   O agente nunca mexe no repositório original. Ele trabalha num clone dentro de `factory/runs/<run-id>/workspace`, na branch `factory/<run-id>`. No fim, a frente só acrescenta essa branch ao alvo.

   Opcionalmente, o alvo pode ter um `.factory.toml` na raiz:

   ```toml
   [checks]
   test = "python -m pytest -q"          # comando da conferência do apply (este é o padrão)

   [review]
   trivial_fixes = ["ruff format ."]     # correções triviais antes de cada revisão (padrão: nenhuma)
   ```

2. Suba o servidor do grafo:

   ```bash
   uv run --project factory langgraph dev --config factory/langgraph.json --no-browser --no-reload
   ```

   A API local fica em `http://127.0.0.1:2024`. O envio de traces ao LangSmith fica desligado no `langgraph.json`.

   O `--no-reload` é necessário. Sem ele, o `langgraph dev` observa o repositório inteiro e reinicia o servidor a cada arquivo que o Dev grava no workspace da frente (`factory/runs/<id>/workspace`), ou que outra frente grava em outro worktree. Depois de mudar o código da fábrica, reinicie o servidor à mão.

3. Em outro terminal, suba a interface local:

   ```bash
   uv run --project factory factory ui
   ```

   Abra `http://127.0.0.1:8710`. A interface e o servidor só aceitam conexões da própria máquina, funcionam sem internet e não carregam nada de terceiros. As credenciais dos sandboxes ficam no backend e nunca chegam ao navegador.

## A interface local

- **Frentes.** A lista mostra todas as frentes, em andamento, em pausa e encerradas, com estado, etapa e gasto. As que esperam você aparecem destacadas.
- **Nova frente.** Preencha três campos:

  | Campo | O que é |
  |---|---|
  | item de roadmap | Markdown com front matter `title` (e opcionalmente `id`) e a descrição no corpo. Veja `factory/fixtures/item.md` |
  | resumo de decisões | opcional. Vazio, o Agente de Produto usa só o item e as suas respostas da frente |
  | repositório-alvo | o caminho do repositório |

  Ao iniciar, a interface abre a visão da frente.
- **Visão da frente.** À esquerda fica o grafo ao vivo, e à direita um painel com abas.
  - **Cores do grafo:**

    | Cor | Estado |
    |---|---|
    | verde | visitado |
    | amarelo | em execução |
    | vermelho, pulsando | em pausa |
    | azul | final |

    As saídas para falha e para encerramento aparecem apagadas. A vista centraliza no nó que pede atenção.
  - **Clique num nó em pausa:** abre a aba **Pausa**, com o formulário daquele tipo de interrupção (veja abaixo). Se a frente recusar a resposta, o motivo aparece e o que você preencheu continua lá.
  - **Clique num nó de agente:** abre o chat dele, somente leitura e atualizado sozinho.
    - **Dev:** uma conversa só.
    - **Revisor:** uma conversa por volta.
    - **Produto:** as respostas com a fonte citada e a pré-revisão.
  - **Relatório e Diff:** o relatório da frente e o diff da branch, arquivo por arquivo.
- **Chat de frente encerrada.** Ele continua disponível pela transcrição gravada no fim, em `runs/<run-id>/sessoes/`. Frentes mais antigas têm o chat reconstruído do `events.jsonl`.

Para desenvolver a interface, rode `factory ui --dev` e `npm --prefix factory/ui run dev`. O Vite fica em `http://127.0.0.1:5173`, com proxy para o backend.

### Sem a interface: Studio ou API local

**Studio.** Ainda funciona, em `https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024`, grafo `frente`. Atenção à privacidade: a página do Studio carrega analytics e gravação de sessão de terceiros (`NOTES.md`, seção 1.5). O conteúdo que ela exibe, como specs e perguntas, pode sair da sua máquina.

**API local do `langgraph dev`.** O mesmo fluxo, sem nenhuma interface:

```bash
T=$(curl -s -X POST localhost:2024/threads -H 'content-type: application/json' -d '{}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["thread_id"])')
curl -s -X POST localhost:2024/threads/$T/runs/wait -H 'content-type: application/json' \
  -d "$(python3 -c 'import json;print(json.dumps({"assistant_id":"frente","input":{"item":open("factory/fixtures/item.md").read(),"resumo_decisoes":"","repositorio":"/tmp/alvo-todo"}}))')"
```

O que está pendente aparece em `curl -s localhost:2024/threads/$T/state`, campo `tasks[].interrupts`. Para responder:

```bash
curl -s -X POST localhost:2024/threads/$T/runs/wait -H 'content-type: application/json' -d '{"assistant_id":"frente","command":{"resume":{"decisao":"aprovar"}}}'
```

## Servidor de execuções e painel

O `langgraph dev` serve uma pessoa numa máquina, e a tela dele (o Studio) carrega analytics e gravação de sessão de terceiros. Para um time, a fábrica tem um servidor próprio, `factory serve`:

- roda as frentes em segundo plano e guarda tudo em Postgres (estado, eventos, sessões);
- exige login pelo Keycloak do time, com um papel de operador, e registra quem tomou cada decisão;
- entrega um painel no navegador que não carrega nada de fora da própria origem;
- retoma sozinho, depois de um reinício, o que estava em andamento, sem reenviar comando ao agente.

A API segue um recorte do [Agent Protocol](https://github.com/langchain-ai/agent-protocol) 0.1.6. O `langgraph dev` continua funcionando para uso local, com a interface local (`factory ui`); os dois usam bancos diferentes, então uma frente iniciada num não aparece no outro.

### Preparar o servidor

1. Gere os segredos do servidor e suba a infraestrutura. O `gateway up` passa a subir também o Postgres do servidor, em `127.0.0.1:4421`:

   ```bash
   uv run --project factory factory serve init
   uv run --project factory factory gateway up
   ```

   O `serve init` acrescenta a `factory/.secrets.env` a senha do banco do servidor e a chave das sessões. Ele só acrescenta o que falta: a chave mestra e a senha do gateway ficam como estão.

2. Crie o cliente e o papel no Keycloak do time. No realm que as pessoas já usam:

   | Onde | O que fazer |
   |---|---|
   | Clients → Create client | Client ID `factory`; **Client authentication** ligado (cliente confidencial); só **Standard flow** |
   | Aba Settings do cliente | **Valid redirect URIs:** `<endereço público>/auth/callback`. **Valid post logout redirect URIs:** `<endereço público>/auth/logged-out` |
   | Aba Advanced | **Proof Key for Code Exchange Code Challenge Method:** `S256` |
   | Aba Roles do cliente | crie o papel `factory-operator` |
   | Client scopes → `factory-dedicated` → Add mapper → Audience | **Included Client Audience:** `factory`; **Add to access token** ligado |
   | Users → a pessoa → Role mapping | atribua o papel `factory-operator` do cliente `factory` a quem vai operar |
   | Aba Credentials do cliente | copie o **Client secret** |

   Depois preencha em `factory/.env`:

   ```bash
   FACTORY_OIDC_ISSUER=https://keycloak.exemplo/realms/time
   FACTORY_OIDC_CLIENT_ID=factory
   FACTORY_OIDC_CLIENT_SECRET=<o segredo copiado>
   FACTORY_PUBLIC_URL=https://fabrica.exemplo
   ```

   Sem emissor, cliente e segredo, ou se o Keycloak não responder, o servidor não sobe. Não existe modo sem login.

   **Keycloak de desenvolvimento.** Para testar na sua máquina sem um Keycloak do time:

   ```bash
   uv run --project factory factory keycloak up
   ```

   Ele sobe em `http://127.0.0.1:4430` com o realm `factory-dev` já pronto: o cliente `factory`, o papel `factory-operator`, a usuária `ana` (com o papel) e o usuário `bruno` (sem o papel). O segredo do cliente e as senhas dos dois estão em `factory/docker/keycloak/factory-dev-realm.json`. São valores públicos de exemplo: esse Keycloak só serve em loopback e nunca deve ser exposto. No `.env`:

   ```bash
   FACTORY_OIDC_ISSUER=http://127.0.0.1:4430/realms/factory-dev
   FACTORY_OIDC_CLIENT_ID=factory
   FACTORY_OIDC_CLIENT_SECRET=<campo "secret" do cliente no arquivo do realm>
   ```

   O servidor e o navegador precisam chegar ao Keycloak pelo mesmo endereço: use `127.0.0.1` nos dois, não `localhost` num e `127.0.0.1` no outro.

3. Cadastre os repositórios que o servidor pode usar, em `factory/repos.toml` (fica fora do git):

   ```toml
   [repos]
   toy = "/tmp/alvo-todo"
   ```

   Pelo servidor, uma frente só começa num repositório cadastrado, escolhido pelo nome. Um caminho livre é recusado, porque a entrega grava uma branch no repositório. O arquivo é relido a cada consulta; cadastrar não exige reinício.

4. Construa o painel (precisa do Node 20 ou mais novo):

   ```bash
   cd factory/panel && npm ci && npm run build
   ```

   Os arquivos vão para `factory/panel/dist`, que o servidor entrega na raiz. Sem eles o servidor sobe do mesmo jeito: a API funciona e a página inicial explica como construir.

5. Suba o servidor e abra `http://127.0.0.1:4420`:

   ```bash
   uv run --project factory factory serve
   ```

   Sem sessão, o navegador é levado à tela de login do Keycloak e volta ao painel.

**Rede.** O servidor escuta só em `127.0.0.1`. Para o time usar, ponha um proxy com TLS na mesma máquina e informe o endereço em `FACTORY_PUBLIC_URL`. Um endereço público `http` fora de loopback é recusado na subida. Exemplo com o Caddy:

```
fabrica.exemplo {
	reverse_proxy 127.0.0.1:4420
}
```

O fluxo de eventos atravessa o `reverse_proxy` do Caddy sem configuração extra (medido em `NOTES.md`). Em outro proxy, desligue o buffer de resposta para `text/event-stream`.

**Limites.** `FACTORY_MAX_ACTIVE_FRONTS` (padrão 4) é o teto de frentes sem estado final, porque cada uma mantém um sandbox, inclusive durante as pausas. Iniciar acima do teto é recusado com a contagem; responder a uma frente em pausa nunca é. Só uma instância do servidor roda sobre o mesmo banco: a segunda é recusada na subida.

### O painel

| Tela | O que mostra |
|---|---|
| **Execuções** (início) | à esquerda, as **pendências**: toda decisão que espera uma pessoa, de qualquer frente, com o tipo e há quanto tempo espera. À direita, as frentes: item, situação (em andamento, aguardando decisão, erro ou o estado final), etapa, gasto e quando começou. As duas listas se atualizam sozinhas a cada poucos segundos |
| **Nova execução** | primeiro, o que iniciar: a frente ou um template de fluxo. Para a frente, o item de roadmap, o resumo de decisões e o repositório, escolhido entre os cadastrados. Para um template, um campo por parâmetro declarado, já com os valores padrão; num campo `cidr`, a tela mostra quantos endereços ele cobre e o que fica bloqueado mesmo dentro dele, como a própria máquina. Se o servidor recusar (limite de execuções, argumento inválido), o motivo aparece na tela |
| **Execução** | o desenho do grafo, com cada nó não iniciado, em andamento, concluído, com falha ou aguardando decisão. Num Run de template, é o desenho da versão fixada no Run, e o nó dos ramos de um `forEach` mostra quantos concluíram ("3 de 4 concluídos"). Também mostra o progresso do agente ao vivo (mensagens, ferramentas, tokens) e o gasto por papel ou por agente; o formulário da decisão pendente, montado a partir das `acoes` da interrupção; o botão **Interromper etapa**, disponível só enquanto um agente executa; e, com a execução encerrada, o relatório |
| **Templates** | os templates do catálogo, com a versão atual e quem gravou. No detalhe de um template: o desenho das tarefas, o YAML e o histórico de versões, cada uma com o autor; uma versão antiga abre com o desenho e o YAML dela. **Exportar YAML** baixa a versão aberta, e **Iniciar Run** leva ao formulário de início (só na versão atual). **Importar template** aceita o YAML colado ou um arquivo; os erros aparecem com o caminho do campo, e nada é gravado |
| **Agentes** | os agentes do catálogo. O formulário de um agente tem o system prompt, o modelo, o orçamento por Run, as ferramentas permitidas e o esquema de saída padrão, sem YAML. Cada gravação com mudança vira uma versão nova, e o histórico mostra quem gravou cada uma. Um Run em andamento continua com as versões congeladas no início dele |

Abrir uma execução no meio do caminho reconstrói a tela a partir dos eventos guardados. Se a conexão cair, o painel reabre o fluxo do último evento recebido. Cada decisão enviada pelo painel fica registrada com o nome de quem estava logado.

Para desenvolver o painel: `npm run dev` em `factory/panel` (as chamadas vão para o servidor em `127.0.0.1:4420`) e `npm test` para os testes.

### Pela API, com token

Scripts usam `Authorization: Bearer` com um token de acesso do mesmo realm. O token precisa trazer o papel de operador. Com o Keycloak de desenvolvimento (defina `SENHA_ANA` e `FACTORY_OIDC_CLIENT_SECRET` com os valores do arquivo do realm):

```bash
API=http://127.0.0.1:4420
TOKEN=$(curl -s -X POST http://127.0.0.1:4430/realms/factory-dev/protocol/openid-connect/token \
  -d grant_type=password -d client_id=factory -d "client_secret=$FACTORY_OIDC_CLIENT_SECRET" \
  -d username=ana -d "password=$SENHA_ANA" | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
AUTH="Authorization: Bearer $TOKEN"

# 1. cria a thread e inicia a frente (o repositório é o nome cadastrado em repos.toml)
T=$(curl -s -X POST $API/threads -H "$AUTH" -H 'content-type: application/json' -d '{}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["thread_id"])')
curl -s -X POST $API/threads/$T/commands -H "$AUTH" -H 'content-type: application/json' \
  -d "$(python3 -c 'import json;print(json.dumps({"id":1,"method":"run.start","params":{"assistant_id":"frente","input":{"item":open("factory/fixtures/item.md").read(),"resumo_decisoes":"","repositorio":"toy"}}}))')"

# 2. acompanha: a situação da thread e, se quiser, o fluxo de eventos (Ctrl+C para sair)
curl -s $API/threads/$T -H "$AUTH" | python3 -c 'import sys,json;t=json.load(sys.stdin);print(t["status"],[(i["interrupt_id"],i["kind"]) for i in t["interrupts"]])'
curl -N -s -X POST $API/threads/$T/stream -H "$AUTH" -H 'content-type: application/json' -d '{"channels":["lifecycle","tasks","custom","input"],"since":0}'

# 3. responde à interrupção pendente, pelo identificador dela
I=$(curl -s $API/threads/$T -H "$AUTH" | python3 -c 'import sys,json;print(json.load(sys.stdin)["interrupts"][0]["interrupt_id"])')
curl -s -X POST $API/threads/$T/commands -H "$AUTH" -H 'content-type: application/json' \
  -d "{\"id\":2,\"method\":\"input.respond\",\"params\":{\"interrupt_id\":\"$I\",\"response\":{\"decisao\":\"abandonar\"}}}"
```

A situação da thread é `busy` (em andamento), `interrupted` (aguardando decisão), `idle` (não iniciada ou encerrada; `final_state` diz qual) ou `error`. Com o `FACTORY_MODEL_MODE=mock-model`, o agente só responde "pong": o propose fica incompleto, a frente para na interrupção `falha_etapa` e o passo 3 acima a encerra. O encerramento pode levar até um minuto: antes de remover o sandbox a frente espera o gasto assentar no gateway, e nesse intervalo a thread continua `busy`.

| Rota | Uso |
|---|---|
| `POST /threads`, `GET /threads/{id}`, `POST /threads/search` | cria, lê (com `values` e `interrupts`) e lista as threads; `{"status": "interrupted"}` filtra |
| `POST /threads/{id}/commands` | `run.start`, `input.respond` e `state.get`. Numa thread em `error`, `run.start` sem `input` retoma do último checkpoint |
| `POST /threads/{id}/stream` | eventos por SSE; `channels` escolhe entre `lifecycle`, `tasks`, `custom` e `input`; `since` é o último `seq` recebido |
| `POST /runs/{id}/cancel` | interrompe a etapa do agente em andamento; a frente cai na decisão `falha_etapa` |
| `POST /agents/search`, `GET /agents/{id}` | os grafos servidos (hoje, `frente`) e o que o recorte não suporta |
| `GET /api/me`, `/api/pending`, `/api/repos`, `/api/limits`, `/api/agents/{id}/graph`, `/api/threads/{id}/report` | quem sou eu, pendências, repositórios, limite, desenho do grafo e relatório |

Um comando ou uma rota do protocolo fora do recorte responde `not_supported`. Requisições com o cookie do painel que alteram estado precisam do cabeçalho `X-Factory-Panel: 1`; com `Bearer` não.

## Fluxos declarados

Além da frente, que está escrita em código, o servidor executa fluxos de agentes descritos em documentos. O modelo lembra o Argo Workflows: um **template** declara o que o fluxo faz e os parâmetros que ele recebe, e cada **Run** é uma execução dele com argumentos. Os documentos ficam no catálogo do servidor, com versões. Um Run fixa a versão do template e congela as versões dos agentes que estavam valendo quando ele começou.

Os documentos têm `apiVersion: orcstrator/v1alpha1` e chaves em inglês. São dois tipos:

**`Agent`**, um agente reutilizável:

```yaml
apiVersion: orcstrator/v1alpha1
kind: Agent
metadata:
  name: summarizer               # kebab-case, único entre os agentes
  description: Summarizes text files.
spec:
  model: factory-dev             # nome de modelo do gateway, com preço conhecido
  budgetUsd: 0.2                 # orçamento da chave virtual deste agente em cada Run
  tools:                         # allow ou deny; o padrão é allow, menos webfetch
    bash: deny
    webfetch: deny
  systemPrompt: |
    You summarize text. Write only the output file you are asked for.
```

**`FlowTemplate`**, o fluxo, com as tarefas em DAG:

```yaml
apiVersion: orcstrator/v1alpha1
kind: FlowTemplate
metadata:
  name: summarize-notes
spec:
  arguments:
    parameters:                  # tipos: string, number, boolean, cidr
      - {name: topic, type: string, required: true}
  sandbox:
    image: orcfactory-agent:0.1  # imagem do sandbox; sem `egress`, o sandbox só alcança o gateway
  tasks:
    - name: draft                # tarefa de agente: termina quando o arquivo existe e passa no esquema
      agent:
        ref: summarizer
        prompt: "Write three bullet points about {{ workflow.parameters.topic }} to draft.json."
        output:
          file: draft.json
          schema: {type: object, required: [bullets], properties: {bullets: {type: array, items: {type: string}}}}
    - name: review               # portão humano: as ações viram um formulário no painel
      dependencies: [draft]
      gate:
        context: {draft: "{{ tasks.draft.outputs }}"}
        actions:
          - {id: approve, effect: continue}
          - id: adjust
            effect: {rerun: draft}   # refaz a tarefa com os campos como orientação e volta ao portão
            fields: [{name: guidance, type: text, required: true}]
          - {id: reject, effect: reject}
    - name: final
      dependencies: [review]
      agent:
        ref: summarizer
        prompt: "Turn {{ tasks.draft.outputs.bullets }} into a short paragraph in final.md."
        output: {file: final.md}
```

A paleta de tarefas tem cinco tipos:

| Tipo | O que faz |
|---|---|
| `agent` | envia o texto ao agente numa sessão do sandbox e espera o arquivo de saída válido; se ele não passar no esquema, a mesma sessão recebe o erro |
| `gate` | pausa o Run com as ações declaradas; `effect` é `continue`, `reject` ou `{rerun: <tarefa anterior>}` |
| `forEach` | roda um agente por item de uma lista (`items`, `as`, `parallelism`), em sessões paralelas do mesmo sandbox; a falha de um ramo não para os outros |
| `repeatUntil` | repete um bloco de tarefas até `condition` ser verdadeira ou até `maxIterations` |
| `aggregate` | entrega a um agente as saídas de uma tarefa anterior (todas as dos ramos de um `forEach`) para consolidar |

As expressões `{{ ... }}` só aceitam caminhos:
- `workflow.parameters.<nome>`;
- `tasks.<tarefa>.outputs[.<caminho>]`, ou `tasks.<portão>.action` e `tasks.<portão>.fields.<campo>`;
- a variável do `forEach`;
- `loop.iteration`, dentro de um `repeatUntil`.

Uma tarefa só pode citar tarefas que terminam antes dela, ou seja, das quais ela depende. Um parâmetro `cidr` em `spec.sandbox.egress` limita a rede do sandbox a esse CIDR. A seção `spec.layout.positions` guarda as posições do desenho e não muda a execução. O fluxo de exemplo completo, um reconhecimento de rede, está em `src/factory/flows/builtin/`.

O servidor valida o documento inteiro antes de gravar e devolve todos os erros de uma vez, cada um com o caminho do campo. As rotas do catálogo exigem a mesma identidade das outras:

| Rota | Uso |
|---|---|
| `GET /api/catalog/templates`, `GET /api/catalog/agents` | lista, com a versão atual e quem gravou |
| `POST /api/catalog/templates`, `POST /api/catalog/agents` | grava um documento: YAML no corpo (`content-type: application/yaml`), ou JSON (o documento, `{"document": …}` ou `{"yaml": "…"}`). Conteúdo igual ao da versão atual não cria versão |
| `GET /api/catalog/{templates,agents}/{nome}?version=N` | o documento numa versão (sem `version`, a atual), o YAML e o histórico |
| `GET /api/catalog/{templates,agents}/{nome}/export?version=N` | o YAML para baixar |
| `DELETE /api/catalog/{templates,agents}/{nome}` | remove; recusado enquanto um Run sem estado final usa o documento ou, para um agente, enquanto um template o referencia |
| `GET /api/catalog/schema` | o JSON Schema dos dois documentos |

```bash
curl -s -X POST $API/api/catalog/agents -H "$AUTH" -H 'content-type: application/yaml' --data-binary @summarizer.yaml
```

### Reconhecimento de rede (o fluxo de exemplo)

O `network-recon` inventaria hosts, portas e serviços dentro de um CIDR autorizado:
1. o `recon-planner` descobre os hosts vivos e propõe os alvos;
2. um portão pede a aprovação do plano;
3. o `recon-scanner` varre os alvos em paralelo, e o planejador consolida os achados, repetindo até 2 voltas para o que ficou incompleto;
4. o relatório sai em Markdown.

O servidor cadastra o template e os dois agentes no catálogo na primeira subida, sem sobrescrever versões editadas depois.

**Atenção:** o recon age sobre a sua rede de verdade. Informe só faixas que você tem autorização para varrer. Quem impõe o escopo é a rede do sandbox, não o prompt:
- o sandbox fica numa rede interna sem saída própria e sem IP da máquina;
- uma saída controlada (`nftables`) deixa passar só o gateway de LLM e o CIDR do Run;
- mesmo dentro do CIDR ficam bloqueados a própria máquina (todos os IPs dela), o loopback e as redes do Docker;
- o sandbox roda sem root e sem capacidades, então a varredura é por conexão (`nmap -sT`), e o agente não troca a rota nem as regras;
- no fim, o relatório lista os destinos que a saída deixou passar e os que bloqueou.

Para preparar:

1. Construa as imagens dos sandboxes: a do agente, a da saída controlada e a do recon, com `nmap`. São construídas localmente e nada é baixado em tempo de Run:

   ```bash
   uv run --project factory factory images build
   ```

2. Os agentes usam os aliases `recon-planner` e `recon-scanner` do gateway, que apontam para o modelo e o preço do Dev (`docker/litellm.config.yaml`). Recrie o LiteLLM para ele ler os aliases novos:

   ```bash
   uv run --project factory factory gateway restart
   ```

   Antes disso, um Run do recon é recusado com "modelo sem preço no gateway", sem criar nada. Outra saída é trocar o modelo dos agentes no painel, na tela **Agentes**, por um alias que já exista, como `factory-dev`.

3. Suba o servidor (`factory serve`) e, no painel, vá em **Nova execução**, escolha `network-recon` e informe o `scope`. O formulário mostra quantos endereços o CIDR cobre e o que fica bloqueado dentro dele.

4. O Run para no portão **Approve the reconnaissance plan**, com os alvos propostos e o escopo efetivo. **Approve and scan** segue para a varredura; **Adjust the plan** refaz o plano com a sua orientação; **Reject** encerra sem varrer.

5. Se um alvo não responder, os outros ramos seguem, e no fim vem uma decisão só: refazer os que falharam, seguir sem eles ou abortar.

Pela API, o mesmo Run:

```bash
T=$(curl -s -X POST $API/threads -H "$AUTH" -H 'content-type: application/json' -d '{}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["thread_id"])')
curl -s -X POST $API/threads/$T/commands -H "$AUTH" -H 'content-type: application/json' \
  -d '{"id":1,"method":"run.start","params":{"assistant_id":"network-recon","input":{"arguments":{"scope":"192.168.10.0/28"}}}}'
```

Para testar sem a rede de verdade, a variável `FACTORY_FLOW_LAB_NETWORKS` do `factory/.env` lista redes do Docker que a saída também alcança, separadas por vírgula. Por exemplo, uma rede com containers de laboratório. Elas saem das exclusões só para os Runs desse servidor. Com `FACTORY_MODEL_MODE=mock-model`, os agentes usam o modelo falso. Ele não grava saída nenhuma, então o Run para na primeira tarefa com uma decisão de falha, e isso basta para conferir o encanamento: sandbox, saída, chaves e eventos.

## O que a frente faz

```
validar_entrada → provisionar → Dev propose ─ pergunta → Agente de Produto ─ responde com fonte → Dev continua
                                            │                            └ escala → [você responde]
                                            └ conferida → commit → pré-revisão do Produto → [você aprova as specs]
[aprovar] → Dev apply → commit → correções triviais → Revisor (sessão própria, sem edição)
   ├ aprovada → branch entregue ao alvo → pronta para integrar
   ├ devolvida (voltas 1 e 2) → Dev corrige na mesma sessão → commit → nova revisão
   └ devolvida na 3ª volta → [você decide]
Qualquer etapa com erro, tempo esgotado ou incompleta depois das retomadas → [você decide]
```

- Cada etapa do Dev só é dada como concluída por **conferência de artefatos**, nunca pelo que o agente diz. O propose está concluído quando a change nova está completa e passa no `openspec validate`. O apply e a correção estão concluídos quando todas as tarefas estão marcadas e os testes passam.
- Cada etapa conferida vira um **commit** na branch `factory/<run-id>`.
- **O sandbox nunca é removido durante uma pausa.** O tempo em pausa não conta no limite de tempo da etapa.
- **Reinício.** Se o `langgraph dev` reiniciar, a frente continua de onde parou, no mesmo sandbox e na mesma sessão, sem reenviar comandos.
- **Estados finais:** `pronta para integrar`, `abandonada` ou `falha`. Em todos, o sandbox é removido, as chaves são revogadas e o relatório é gravado.

## Responder às interrupções

Toda interrupção traz `tipo`, `contexto`, `respostas_aceitas`, `exemplo` e `acoes`. Uma resposta inválida é recusada: a mesma interrupção volta com o campo `resposta_recusada`, que explica o motivo.

| `tipo` | Quando | Respostas |
|---|---|---|
| `pergunta` | o Dev perguntou algo que o Agente de Produto não achou no item nem no resumo | `{"respostas": [["Opção"], ["texto livre"]]}`: uma lista por pergunta "aguardando você", na ordem. As perguntas já respondidas pelo Produto aparecem com a resposta e a fonte |
| `aprovacao_specs` | o propose foi conferido e o Produto fez a pré-revisão. O contexto traz a proposal, as specs e as divergências | `{"decisao": "aprovar"}`, `{"decisao": "ajustar", "orientacao": "..."}` ou `{"decisao": "rejeitar"}` |
| `revisao_esgotada` | o Revisor devolveu a implementação pela 3ª vez | `{"decisao": "aceitar"}`, `{"decisao": "mais_uma_volta", "orientacao": "..."}` ou `{"decisao": "abandonar"}` |
| `falha_etapa` | uma etapa terminou em erro, tempo esgotado ou incompleta, ou foi interrompida pelo operador. `orcamento_esgotado` indica falta de orçamento | `{"decisao": "tentar_de_novo", "orientacao": "(opcional)"}` ou `{"decisao": "abandonar"}` |

**Etapa interrompida.** Quando o operador interrompe uma etapa do agente pelo servidor de execuções, a sessão é abortada e a frente pede a decisão `falha_etapa` com `resultado` igual a `interrompida` e `causa` igual a `interrompida pelo operador`. O sandbox continua de pé. "Tentar de novo" continua a etapa na mesma sessão, com a orientação que você der; se a etapa era a revisão, a volta é refeita.

**Ações (`acoes`).** As mesmas respostas, em forma de formulário. É o que o painel usa para montar a tela sem conhecer o tipo da decisão; quem usa a API direto pode continuar com `respostas_aceitas` e `exemplo`. Cada ação tem:

| Campo | Significado |
|---|---|
| `id`, `rotulo` | identificador e texto do botão |
| `resposta` | a parte fixa da resposta, por exemplo `{"decisao": "ajustar"}` |
| `campos` | o que a pessoa preenche. Cada campo tem `nome`, `rotulo`, `tipo` (`texto`, `escolha` ou `multipla`), `obrigatorio` e, quando couber, `opcoes` e `texto_livre` (aceita um texto fora das opções) |
| `campos_em` | só nas perguntas: os campos vão numa lista sob essa chave, na ordem, cada valor como lista de textos |

A resposta enviada é `resposta` mais os campos preenchidos, cada um sob o próprio `nome`. Exemplo da ação "ajustar" da aprovação das specs:

```json
{"id": "ajustar", "rotulo": "Ajustar", "resposta": {"decisao": "ajustar"},
 "campos": [{"nome": "orientacao", "rotulo": "O que mudar nas specs", "tipo": "texto", "obrigatorio": true}]}
```

**Autoria.** Cada decisão fica no histórico e no relatório com `autor` e `quando`. No servidor de execuções, o autor é a pessoa logada que respondeu. No `langgraph dev`, que não tem login, o autor é `local`.

## Resultado de uma frente

Tudo fica em `factory/runs/<run-id>/`:

| Arquivo | Conteúdo |
|---|---|
| `report.md`, `report.json` | estado final, etapas (resultado, tempo ativo, ferramentas, tokens), commits, perguntas e respostas com a origem (Produto ou humano), pré-revisão, voltas de revisão, decisões humanas com autor e momento, e gasto por papel |
| `events.jsonl` | eventos das sessões do agente, no formato do spike |
| `sessoes/` | transcrição de cada sessão de agente (`dev.json`, `revisor-<volta>.json`), gravada antes de o sandbox ser removido |
| `workspace/` | o clone com a branch da frente |
| `sandbox.json` | endereço e credenciais do sandbox enquanto ele existe (permissão 600). Depois da remoção, ficam só o `run_id` e a branch |
| `final.json` | marcador de frente encerrada, usado pela limpeza |

## Limpeza

```bash
uv run --project factory factory cleanup
```

Remove sandboxes e revoga chaves de frentes encerradas (com `final.json`) ou sem pasta. **Uma frente em pausa nunca é tocada**, por mais tempo que esteja parada. A limpeza só considera os sandboxes criados para a mesma pasta de execuções.

## Testes

Os unitários não precisam de infraestrutura:

```bash
uv run --project factory pytest factory -m "not docker and not litellm and not postgres and not keycloak"
```

Os do servidor de execuções marcados com `postgres` precisam de um Postgres qualquer (cada teste cria e remove o próprio banco); os marcados com `keycloak` precisam também do Keycloak de desenvolvimento no ar:

```bash
docker run -d --name orcfactory-test-pg -e POSTGRES_PASSWORD=teste-local -p 127.0.0.1:54329:5432 postgres:17-alpine
FACTORY_TEST_DATABASE_URL=postgresql://postgres:teste-local@127.0.0.1:54329/postgres \
  uv run --project factory pytest factory -m "postgres or keycloak"
```

Os do painel rodam com `npm test` em `factory/panel`. Eles usam sequências de eventos gravadas de frentes reais (`panel/src/fixtures/`); `tests/server/test_panel_fixtures.py` confere que o servidor ainda emite o que está gravado.

Os de integração precisam do gateway da fábrica e da imagem do agente. Eles usam o `mock-model` e não gastam tokens:

```bash
uv run --project factory pytest factory
```

Os da interface local (`factory ui`):

```bash
npm --prefix factory/ui test
```

As sondas (`factory/probes/`) registram em `NOTES.md` os fatos que decidiram o desenho. `opencode_api.py` e `product_real.py` gastam alguns centavos do modelo real. `devserver_e2e.py` roda a frente no `langgraph dev` com o `mock-model`; `server_e2e.py` faz o mesmo no `factory serve`, com token do Keycloak de desenvolvimento. `panel_demo.py` sobe o servidor com um agente de mentira, para ver o painel sem gastar modelo.
