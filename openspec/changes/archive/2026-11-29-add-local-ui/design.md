# Design

## Context

A motivação está em `proposal.md` e os requisitos nas specs desta change.

O que existe hoje:

- **O grafo da frente** (`factory/src/factory/graph/`) é servido pelo `langgraph dev`, em `127.0.0.1:2024`.
- **As interrupções** trazem `tipo`, `contexto`, `respostas_aceitas` e `exemplo`. Uma resposta inválida volta com `resposta_recusada` (design de `add-front-graph`, D9).
- **Os artefatos de cada frente** ficam em `factory/runs/<run_id>/`: `events.jsonl` (eventos das sessões), `report.md`/`report.json`, `final.json` e `workspace/` (o clone, com a branch `factory/<run_id>`). Enquanto o sandbox existe, `sandbox.json` (permissão 600) guarda a porta e a senha do OpenCode.
- **O estado do grafo** tem `sessao_dev`, mas só a sessão do Revisor da volta atual (`sessao_revisor`). Quando a frente termina, o sandbox é removido e a conversa só fica no `events.jsonl`. Esse arquivo só tem o que o driver viu enquanto acompanhava, sem a mensagem enviada.

Fatos verificados na API local do `langgraph dev` (langgraph-api 0.19.1):

| Endpoint | O que devolve |
|---|---|
| `GET /assistants/{id}/graph` | nós (`id`) e arestas (`source`, `target`, `conditional`): 21 e 50 para a frente |
| `POST /threads/search` | as threads, com `status` (`idle`, `busy`, `interrupted` ou `error`), `values` e as interrupções |
| `POST /threads/{id}/history` | os checkpoints, com o `next` de cada um |
| `GET /threads/{id}/state` | o estado atual, com `next` e `tasks[].interrupts` |
| `POST /threads/{id}/runs` | inicia ou retoma uma execução sem esperar ela terminar |

O Node 24 e o npm 11 estão instalados. Starlette 1.10 e uvicorn 0.55 já estão no venv, porque vêm com o `langgraph-cli[inmem]`.

## Goals / Non-Goals

**Goals:**

- Conduzir uma frente inteira pela interface, sem Studio e sem rede externa.
- Não expor credenciais nem permitir que outro site use a interface.
- Chat de cada agente disponível durante e depois da frente.

**Non-Goals:**

- Escrever livremente na sessão de um agente. Fica fora por decisão: só se responde a pausas.
- Várias frentes em paralelo, ondas, Planejador e Agregador. A interface lista várias frentes, mas cada uma é independente.
- Autenticação de usuários, já que a interface é local de uma pessoa só.
- Editar artefatos pela interface.
- Atualização por push. O v1 usa polling (D5).

## Decisions

### D1. Backend Starlette no pacote `factory`, servindo API e SPA

O backend fica em `factory/src/factory/ui/` e é iniciado com `factory ui [--port 8710] [--langgraph http://127.0.0.1:2024]`. Ele roda com uvicorn, preso a `127.0.0.1`, e serve:

- `/api/*`: JSON, montado a partir do `langgraph dev` e dos arquivos da pasta de execuções;
- `/`: os arquivos estáticos de `factory/ui/dist`, com o fallback da SPA.

Starlette e uvicorn passam a ser dependências declaradas no `pyproject`, nas versões já instaladas.

- *Alternativa: FastAPI.* Seria mais uma dependência sem ganho real para uns dez endpoints.
- *Alternativa: o navegador falar direto com o `langgraph dev`.* Não daria para mostrar o chat sem expor a senha do sandbox, e o `langgraph dev` não tem as proteções do D2.

Endpoints:

| Método e rota | O que faz |
|---|---|
| `GET /api/grafo` | nós e arestas, do `/assistants/{id}/graph`, em cache |
| `GET /api/frentes` | lista de frentes, a partir de `threads/search` (D4) |
| `POST /api/frentes` | cria a thread e inicia a execução com `{item, resumo_decisoes, repositorio}` |
| `GET /api/frentes/{thread}` | estado da frente, interrupção pendente, estado de cada nó (D4) e sessões |
| `POST /api/frentes/{thread}/resposta` | retoma com `Command(resume=...)`, por `POST /threads/{id}/runs` |
| `GET /api/frentes/{thread}/chat/{agente}` | `agente` é `dev`, `revisor-<volta>` ou `produto` (D6) |
| `GET /api/frentes/{thread}/relatorio` | `report.md` e `report.json` |
| `GET /api/frentes/{thread}/diff` | diff da branch (D8) |

### D2. Proteções: Host, Origin e cabeçalho próprio

Um middleware recusa com 403:

- qualquer requisição cujo `Host` não seja `127.0.0.1:<porta>` ou `localhost:<porta>`. Isso barra o DNS rebinding.
- as requisições `POST` sem o cabeçalho `X-Factory-UI: 1`.
- as requisições `POST` cujo `Origin`, quando presente, seja diferente da origem da própria interface.

Não há nenhum cabeçalho CORS. Um site de fora não consegue mandar o cabeçalho próprio sem um preflight, e o preflight falha.

O cliente da SPA sempre manda `X-Factory-UI`. Em desenvolvimento, o proxy do Vite repassa o cabeçalho, e a origem do Vite (`localhost:5173`) é aceita só com `--dev`.

### D3. Credenciais só no backend

O backend lê o `sandbox.json` para falar com o OpenCode. As respostas para o navegador são montadas campo a campo, a partir das mensagens (D6), e nunca repassam o `sandbox.json` nem cabeçalhos de autenticação.

Um teste confere que nenhuma resposta da API contém a senha nem as chaves de um `sandbox.json` de teste.

### D4. Estado da frente e dos nós

O estado de cada nó é calculado no backend, que entrega para a SPA uma lista pronta (`{nó: estado}`).

**Visitados.** São os nós que aparecem no `next` de algum checkpoint do histórico, menos o último.

**Último checkpoint.**

| `status` da thread | Nós do `next` |
|---|---|
| `busy` | em execução |
| `interrupted` | em pausa (quem tem `tasks[].interrupts`) |
| `idle`, com `estado_final` | `encerrar` aparece como final |
| `error` | o erro aparece no topo da visão; os nós do `next` ficam como em execução, com marca de erro |

O papel de cada nó (Dev, Revisor, Produto, humano ou sistema) vem do prefixo do nome. A tabela fica no backend, então a SPA não conhece nomes de nós.

**Estado da frente na lista.** Ele é derivado de `status`, `values.estado_final` e da interrupção pendente: em andamento, em pausa (com o tipo), encerrada (com o estado final) ou com erro. O gasto vem de `values.gasto`.

### D5. Atualização por polling

A visão da frente consulta `GET /api/frentes/{thread}` a cada 1,5 s e o chat aberto a cada 2 s, enquanto a frente não está encerrada. A lista é consultada a cada 3 s. Isso garante o limite de 3 s da spec.

- *Alternativa: SSE, repassando o `GET /threads/{id}/stream`.* É mais complexa: reconexão e junção com o histórico do chat. Fica para quando houver várias frentes em paralelo.

### D6. Chat: três fontes, um formato

O formato comum é uma lista de mensagens:

```
{id, papel, partes: [{tipo: texto|ferramenta|pergunta, texto, ferramenta, estado}]}
```

As fontes, em ordem de preferência:

1. **Sandbox vivo.** Se o `sandbox.json` não estiver marcado como removido, o backend lê `GET /session/{id}/message` com a senha guardada no `sandbox.json`, com timeout curto. Não usa `attach`, que espera o servidor e pode religar o container: a interface só lê.
2. **Transcrição gravada.** `runs/<id>/sessoes/<agente>.json`, gravada pelo `encerrar` (D7).
3. **`events.jsonl`.** Reconstrói as mensagens agrupando `message.updated` (papel) e `message.part.updated` (partes, pelo `id`, ficando com a última versão de cada uma). A leitura fica em cache pelo `mtime` do arquivo.

O chat do Produto não é uma sessão: ele é montado do estado da frente. Mostra as perguntas, com a resposta, a fonte e a citação (`perguntas_registro`), as respostas em curso (`respostas_produto`) e a pré-revisão (`prerevisao`).

### D7. Mudanças no grafo da frente

**Sessões no estado.** Um campo novo, `sessoes_revisor: Annotated[list, operator.add]`, recebe um `{volta, sessao}` a cada `revisor_preparar`. A `sessao_dev` já existe. O endpoint de chat usa esses campos.

**Transcrição no `encerrar`.** Antes do `teardown`, para a sessão do Dev e cada sessão do Revisor, o `encerrar` grava `GET /session/{id}/message` em `runs/<id>/sessoes/dev.json` e `revisor-<volta>.json`. Isso passa por um método novo do `Deps`, `transcripts(run_id, sessoes)`. Uma falha vira um registro no relatório (`transcricoes`), e a frente segue encerrando.

### D8. Diff

O diff é calculado no clone (`workspace/`), entre o ponto de partida e a branch: `git merge-base HEAD origin/HEAD` até `factory/<run_id>`. O `origin` do clone é o repositório-alvo.

O backend devolve a lista de arquivos (`--numstat`) e o patch de cada um. O total é limitado a 400 KB, configurável, com o aviso `truncado: true`. O diff funciona mesmo depois do fim da frente, porque o clone continua no disco.

### D9. SPA: React, Vite, React Flow e dagre, sem roteador

O projeto fica em `factory/ui/`, com TypeScript e lockfile versionado. As versões são exatas, publicadas há pelo menos duas semanas na data da proposta:

| Uso | Pacote e versão |
|---|---|
| execução | `react` / `react-dom` 19.3.1, `@xyflow/react` 12.12.1, `@dagrejs/dagre` 3.1.3 |
| build | `vite` 8.3.8, `@vitejs/plugin-react` 6.3.0, `typescript` 7.0.2 |
| testes | `vitest` 5.1.0, `jsdom` 31.0.1, `@testing-library/react` 16.3.3 |

O React Flow 13 e o Vite 8.4 são recentes demais e ficam de fora.

**Navegação.** São três telas por hash (`#/`, `#/nova`, `#/frente/<thread>`), sem roteador.

**Visão da frente.** O grafo fica à esquerda, com layout dagre de cima para baixo calculado no cliente e cores por estado. O painel à direita tem abas:

- Pausa, que só aparece quando há uma;
- Dev;
- Revisor, com seletor de volta;
- Produto;
- Relatório;
- Diff.

Clicar num nó em pausa abre a aba Pausa. Clicar num nó de agente abre a aba daquele agente.

**Formulários de pausa.** Cada tipo de interrupção tem um componente próprio, que monta a resposta no formato da frente. Se a frente recusar, o texto de `resposta_recusada` aparece sobre o formulário, com o que você preencheu mantido.

**Estilo.** CSS próprio com fontes do sistema, sem CDN e sem fontes externas. A spec pede que a interface funcione sem internet.

**Build.** `npm --prefix factory/ui ci` seguido de `npm --prefix factory/ui run build` gera `factory/ui/dist`, que fica fora do git. O `factory ui` recusa subir sem o `dist` e diz como construí-lo. Para desenvolver, `npm --prefix factory/ui run dev` sobe o Vite, com proxy de `/api` para o backend.

### D10. Testes

**Backend.** pytest, com a API do `langgraph dev` simulada (`httpx.MockTransport`) e pastas de execução temporárias. Os testes cobrem:

- o estado dos nós em cada `status`;
- a lista;
- iniciar e responder;
- as três fontes do chat;
- o diff com truncamento;
- as proteções do D2;
- a ausência de credenciais nas respostas.

**Grafo.** Testes das sessões do Revisor no estado e da transcrição no `encerrar`, com os fakes do v0.

**SPA.** vitest, com jsdom e Testing Library: os formulários de cada tipo de pausa (resposta montada, recusa exibida), as cores por estado e o layout sem sobreposição.

**Ponta a ponta.** O `langgraph dev` com o `mock-model` e o `factory ui`. A frente é iniciada e conduzida pela interface no navegador embutido do app, que alcança o localhost quando a própria página está nele. O resultado fica no `NOTES.md`.

## Risks / Trade-offs

- **[Polling com várias abas ou frentes]** Uma pessoa com poucas frentes não pesa. A lista consulta a cada 3 s e a visão só consulta a frente aberta.
- **[API do `langgraph dev` muda entre versões]** As versões estão fixadas no `pyproject` e o adaptador fica num módulo só (`ui/langgraph_api.py`), com testes de contrato sobre respostas gravadas.
- **[`events.jsonl` grande]** Uma frente real gerou 1,1 MB. A leitura fica em cache pelo `mtime`, e a reconstrução só roda para frentes sem sandbox e sem transcrição.
- **[A transcrição só existe para frentes encerradas depois desta change]** As frentes antigas usam o `events.jsonl`, sem a mensagem enviada pela frente. A spec aceita isso.
- **[TypeScript 7]** É a reescrita nativa, e alguma ferramenta do ecossistema pode estranhá-la. Se o `vite build` ou o `vitest` falharem por causa dela, o plano B é fixar o TypeScript 5.9, a última da série 5, e anotar no `NOTES.md`.
- **[Node como requisito de build]** O Node só é necessário para construir a interface. Quem não for mexer no frontend constrói uma vez.

## Migration Plan

1. `uv sync --project factory`, que traz Starlette e uvicorn declarados.
2. `npm --prefix factory/ui ci && npm --prefix factory/ui run build`.
3. Com o `langgraph dev` no ar, `uv run --project factory factory ui` e abrir `http://127.0.0.1:8710`.

O Studio continua funcionando. Para reverter, basta não usar o `factory ui`, já que as mudanças no grafo são aditivas.
