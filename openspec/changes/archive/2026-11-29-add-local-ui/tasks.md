# Tasks

## 1. Grafo da frente: sessões e transcrição

- [x] 1.1 Acrescentar `sessoes_revisor` (lista acumulada de `{volta, sessao}`) ao estado e preenchê-la no `revisor_preparar`, inclusive nas voltas refeitas depois de uma falha. Verificar com teste do grafo: três voltas de revisão deixam três sessões com o número da volta.
- [x] 1.2 Acrescentar `transcripts(run_id, sessoes)` ao `Deps` (no real, `GET /session/{id}/message` com a senha do `sandbox.json`) e gravar `runs/<id>/sessoes/dev.json` e `revisor-<volta>.json` no `encerrar`, antes do `teardown`. A falha vai para o relatório (`transcricoes`) sem impedir o encerramento. Verificar com testes do grafo: os arquivos existem na frente pronta, o sandbox é removido depois deles, e um sandbox perdido gera o registro no relatório com estado final normal.
- [x] 1.3 Verificar com teste de integração (`mock-model`) que, numa frente abandonada depois do propose, a transcrição gravada tem a mensagem enviada e a resposta "pong".

## 2. Backend da interface

- [x] 2.1 Declarar `starlette` e `uvicorn` no `pyproject` (versões instaladas), criar `factory/src/factory/ui/` (app, `langgraph_api.py`) e o comando `factory ui [--port] [--langgraph] [--dev]`, preso a 127.0.0.1, que recusa subir sem `factory/ui/dist` e diz como construir. Verificar com teste: o app responde em `/api/grafo` com o grafo simulado, e o comando falha com a instrução quando falta o `dist`.
- [x] 2.2 Implementar as proteções do D2: `Host` local, `X-Factory-UI` e `Origin` nos `POST`, sem cabeçalhos CORS, e a origem do Vite aceita só com `--dev`. Verificar com testes: `Host` estranho dá 403; `POST` sem o cabeçalho ou com `Origin` de outro site dá 403 e não cria frente; `GET` normal funciona.
- [x] 2.3 Implementar `GET /api/grafo`, `GET /api/frentes` e `GET /api/frentes/{thread}`, com o estado de cada nó (D4) e o papel por nó. Verificar com testes sobre respostas gravadas do `langgraph dev`: em andamento (nó em execução e visitados), em pausa (tipo e nó em pausa), encerrada (estado final) e erro.
- [x] 2.4 Implementar `POST /api/frentes` e `POST /api/frentes/{thread}/resposta`, que iniciam ou retomam sem esperar a execução. Verificar com testes: os corpos enviados ao `langgraph dev` têm `input` ou `command.resume` no formato da frente.
- [x] 2.5 Implementar o chat (D6) com as três fontes (sandbox vivo, transcrição, `events.jsonl` com cache por `mtime`) e o chat do Produto montado do estado. Verificar com testes: cada fonte vira o formato comum, a ordem de preferência é respeitada, a reconstrução do `events.jsonl` usa a última versão de cada parte, e uma resposta do chat com sandbox vivo não contém a senha nem as chaves do `sandbox.json` de teste.
- [x] 2.6 Implementar `GET /api/frentes/{thread}/relatorio` e `GET /api/frentes/{thread}/diff` (D8), com limite de tamanho. Verificar com testes num clone temporário: arquivos e patches certos, e `truncado: true` acima do limite.

## 3. SPA

- [x] 3.1 Criar `factory/ui/` (Vite, React, TypeScript) com as versões exatas do D9 e o lockfile, ignorar `factory/ui/dist` e `node_modules` no git, e configurar o proxy de desenvolvimento e o vitest. Verificar que `npm --prefix factory/ui ci`, `run build` e `run test` passam, e que o `dist` não aparece no `git status`.
- [x] 3.2 Implementar o cliente da API (sempre com `X-Factory-UI`), a navegação por hash e a lista de frentes, com o destaque das pausadas e o polling de 3 s. Verificar com teste de componente: a lista mostra estado, tipo da pausa, etapa e gasto, e destaca as frentes em pausa.
- [x] 3.3 Implementar o formulário de nova frente. Verificar com teste de componente: envia item, resumo e repositório e leva à visão da frente.
- [x] 3.4 Implementar a visão do grafo (React Flow com dagre de cima para baixo, cores por estado, polling de 1,5 s). Clicar em nó pausado abre a aba Pausa; clicar em nó de agente abre o chat dele. Verificar com teste: cada estado tem a sua classe, o layout não sobrepõe nós, e o clique abre a aba certa.
- [x] 3.5 Implementar os formulários de pausa: pergunta (respondidas pelo Produto sem campo, opções e texto livre), aprovação das specs (proposal, specs, pré-revisão; aprovar, ajustar com orientação, rejeitar), revisão esgotada e falha de etapa. A resposta recusada aparece com o motivo e o formulário fica preenchido. Verificar com testes de componente: a resposta montada por tipo, a orientação obrigatória em ajustar, e a recusa exibida.
- [x] 3.6 Implementar as abas de chat (Dev, Revisor com seletor de volta, Produto), relatório e diff por arquivo. Verificar com testes de componente: mensagens, ferramentas e perguntas renderizadas, e o aviso de diff truncado.

## 4. Integração e documentação

- [x] 4.1 Ponta a ponta com o `mock-model`: subir o `langgraph dev` e o `factory ui`, iniciar uma frente pela interface no navegador embutido e conferir:
  - o nó em pausa destacado em até 3 s;
  - a falha de etapa respondida pelo formulário;
  - o chat do Dev com a mensagem e o "pong";
  - o relatório no fim.

  Conferir também que a página não faz nenhuma requisição fora de 127.0.0.1. Registrar no `NOTES.md`.
- [x] 4.2 Frente real pela interface com o toy-repo e o resumo vazio: responder às perguntas e aprovar as specs pela interface, e acompanhar o chat ao vivo do Dev e do Revisor. Registrar no `NOTES.md` o que funcionou e o que atrapalhou.
- [x] 4.3 Atualizar o `factory/README.md`: construir e abrir a interface, cada tela, e o Studio passando a ser opcional. Verificar que os comandos documentados rodam como escritos.

## Workflow follow-up

- Arquivar a change depois da revisão, sincronizando as specs `factory-ui` e `front-graph`.
