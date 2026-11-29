# Proposal

## Why

O v0 da fábrica é operado pelo LangGraph Studio, mas o Studio não roda local. A interface é uma página da LangChain que carrega analytics e gravação de sessão de terceiros, e o que ela exibe (specs, perguntas, código) pode sair da máquina (`factory/NOTES.md`, 1.5). Também não há como ver a conversa de cada agente nem clicar num nó pausado para responder, como pede o desenho da fábrica. Agora que uma frente funciona de ponta a ponta, esta é a peça que faz o humano no laço ser confortável.

## What Changes

- Nova interface local (`factory/ui/`), feita com React, Vite e React Flow. Ela é servida por um backend Python pequeno (`factory ui`), que escuta só em 127.0.0.1 e funciona sem internet.
- O backend faz a ponte com a API local do `langgraph dev` e com as sessões OpenCode dos sandboxes. As credenciais dos sandboxes ficam no backend e nunca chegam ao navegador.
- O que a interface permite:
  - **Lista de frentes:** em andamento, em pausa e encerradas, com estado, etapa atual e gasto.
  - **Iniciar frente:** pelo formulário (item, resumo de decisões, repositório-alvo).
  - **Grafo da frente ao vivo:**
    - nós visitados;
    - o nó em execução;
    - os nós pausados, com destaque;
    - a falha.
  - **Nó pausado:** clicar nele abre o formulário da interrupção (pergunta, aprovação das specs, revisão esgotada, falha de etapa) ao lado do chat do agente envolvido. Uma resposta recusada mostra o motivo.
  - **Chat por agente:** Dev, Revisor (por volta) e Agente de Produto. É somente leitura e se atualiza sozinho. Você só escreve para responder a uma pausa.
  - **Relatório e diff:** o relatório e o diff da branch da frente.
- Mudanças no grafo da frente para a interface funcionar depois do fim:
  - as sessões de cada agente ficam registradas no estado;
  - a transcrição das sessões é gravada na pasta da execução antes de o sandbox ser removido.

## Capabilities

### New Capabilities

- `factory-ui`: a interface local da fábrica. Cobre:
  - o acesso só local e as proteções contra uso por outros sites;
  - a lista e o início de frentes;
  - o grafo ao vivo e os estados dos nós;
  - a resposta às interrupções;
  - o chat por agente;
  - o relatório e o diff.

### Modified Capabilities

- `front-graph`: as sessões dos agentes passam a ser identificáveis por papel e por volta de revisão, e a transcrição delas é preservada quando a frente termina.

## Impact

- **Código novo:**
  - `factory/ui/`: projeto Vite com React 19, TypeScript, React Flow 12 e dagre, com lockfile;
  - `factory/src/factory/ui/`: backend em Starlette e uvicorn, que já vêm com o `langgraph-cli[inmem]` e passam a ser dependências declaradas;
  - o comando `factory ui`.
- **Código alterado:** nós `revisor_*` e `encerrar` do grafo (sessões no estado e transcrição), e o relatório.
- **Dependências de build:** Node 24 e npm, só para construir a interface. A interface construída (`factory/ui/dist`) é servida pelo backend.
- **O Studio continua funcionando,** mas deixa de ser o caminho documentado.
