# Proposal

## Why

A frente só pode ser operada pelo LangGraph Studio ou por `curl` contra o `langgraph dev`. O Studio carrega gravação de sessão e analytics de terceiros (NOTES.md, seção 1.5), o que impede o uso com dados de clientes, e o `langgraph dev` é um servidor de desenvolvimento para uma pessoa em `127.0.0.1`. O objetivo seguinte é um time montar e operar os próprios fluxos num servidor compartilhado, e isso exige antes um servidor e uma tela que sejam nossos. Esta change entrega os dois para a frente que já existe, sem mexer na topologia.

## What Changes

- **Servidor de execuções próprio**, iniciado por `factory serve`:
  - expõe um recorte do Agent Protocol 0.1.6: comandos por thread (`run.start`, `input.respond`, `state.get`), fluxo de eventos por thread com reconexão, busca de threads, lista de agentes e cancelamento;
  - guarda checkpoints, threads, execuções e eventos em Postgres;
  - executa cada frente em segundo plano e retoma, ao subir, o que estava em andamento quando caiu;
  - limita o número de frentes ativas ao mesmo tempo;
  - só inicia uma frente para um repositório cadastrado no servidor.
- **Painel web** servido pelo próprio servidor, sem nenhuma requisição a terceiros:
  - lista de execuções;
  - caixa de pendências de todas as execuções;
  - tela da execução, com o desenho do grafo, o estado de cada nó, o progresso ao vivo e o formulário da decisão pendente.
- **Login por OIDC com Keycloak:**
  - o painel usa sessão por cookie; scripts usam token `Bearer`;
  - só entra quem tem um papel de operador no Keycloak;
  - o servidor não tem modo sem autenticação: sem configuração válida, ele não sobe.
- **Ajustes no grafo da frente:**
  - cada interrupção passa a descrever as ações aceitas e os campos de cada uma como dado, para o painel montar o formulário;
  - cada decisão humana registra quem decidiu e quando;
  - o operador pode interromper uma etapa em andamento, e isso vira a mesma decisão humana de uma falha de etapa.
- **Convivência:** o `langgraph dev` e o `langgraph.json` continuam funcionando com o mesmo grafo durante a transição.

Fora desta change: formato declarativo de fluxos, editor de canvas, ramos paralelos, engajamentos com escopo de rede, fila de sandboxes, permissão por cliente e a remoção do `langgraph dev`.

## Capabilities

### New Capabilities

- `run-server`: o servidor de execuções da fábrica, que abrange:
  - o recorte do Agent Protocol que ele atende;
  - a persistência em Postgres e a retomada ao subir;
  - a execução em segundo plano e o cancelamento;
  - o fluxo de eventos com reconexão;
  - os repositórios cadastrados e o limite de frentes ativas.
- `operator-panel`: o painel web do operador, com a lista de execuções, a caixa de pendências, a tela da execução e a garantia de não carregar nada de terceiros.
- `operator-auth`: a autenticação e a autorização dos operadores, com login OIDC, papel exigido, sessão do painel, token para scripts e a identidade entregue ao servidor.

### Modified Capabilities

- `front-graph`:
  - a interrupção passa a trazer as ações aceitas e os campos de cada uma de forma estruturada;
  - cada decisão humana registra o autor e o momento, e o relatório os mostra;
  - uma etapa do agente pode ser interrompida pelo operador, o que leva à decisão humana de falha de etapa.

## Impact

- **Código novo:**
  - `factory/src/factory/server/`, com a aplicação FastAPI, a persistência, o executor e a autenticação;
  - `factory/panel/`, com o painel em React;
  - o comando `factory serve` e a preparação dos segredos do servidor.
- **Código alterado:** `graph/nodes.py` (interrupções estruturadas, autoria, interrupção de etapa), `session.py` (parada cooperativa do acompanhamento), `report.py` (autor das decisões), `config.py`, `cli.py` e o `README.md`.
- **Dependências novas no Python:** FastAPI, uvicorn, `langgraph-checkpoint-postgres`, psycopg e uma biblioteca de OIDC. O pacote `langchain_protocol`, que já vem com o `langgraph`, passa a ser usado diretamente.
- **Ferramenta nova no repositório:** Node, para construir o painel. Os testes do servidor não dependem dele.
- **Infraestrutura:** um Postgres próprio do servidor no compose, com porta em `127.0.0.1`. Um Keycloak é necessário para rodar o servidor; para desenvolvimento, o compose oferece um opcional.
- **API:** quem usa o servidor novo fala o recorte do Agent Protocol, que não é a API do `langgraph dev`. Os exemplos em `curl` do README e a sonda `devserver_e2e.py` continuam valendo só para o `langgraph dev`.
- **Operação:** o servidor passa a poder escutar fora de `127.0.0.1`, atrás de um proxy com TLS.
