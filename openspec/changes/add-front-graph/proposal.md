# Proposal

## Why

O spike provou que um agente OpenCode headless leva um item de roadmap de propose até apply sozinho (4 de 4 execuções, cerca de US$ 0,02 cada). Mas ele roda em linha reta, num terminal, sem pausa e sem revisão. Agora dá para construir a primeira peça real da fábrica: uma **frente de trabalho** como grafo LangGraph, com checkpoint, pausas para humano e o ciclo Dev ↔ Revisor. É a unidade que o Planejador vai multiplicar em ondas depois.

## What Changes

- Novo pacote `factory/`, separado do `spike/`, que fica congelado como referência. Ele reaproveita, adaptando, o sandbox, o driver de sessão e as conferências do spike.
- **Grafo da frente** em LangGraph, servido por `langgraph dev` e operado pelo LangGraph Studio:
  - **Entrada:** um item de roadmap, o resumo de decisões do explore e o caminho de um repositório git local.
  - **Fluxo:**
    1. Dev propose.
    2. Respostas às perguntas do agente.
    3. Pré-revisão do Agente de Produto.
    4. Sua aprovação das specs.
    5. Dev apply.
    6. Revisor híbrido, com até 3 voltas.
  - **Estados finais:** pronta para integrar, abandonada ou falha.
- **Toda decisão humana passa por `interrupt()`:** aprovar specs, responder pergunta escalada, decidir depois de 3 voltas de revisão e decidir depois de uma falha. Você responde pelo Studio.
- **O sandbox nunca é removido durante uma pausa.** O grafo sobrevive ao reinício do servidor e se reconecta ao sandbox e à sessão que ficaram em andamento.
- **Agente de Produto:**
  - Responde às perguntas do Dev só quando encontra a resposta no item ou no resumo de decisões, e cita o trecho. Sem fonte, escala para você.
  - Faz a pré-revisão: compara a change proposta com o item e o resumo e lista divergências.
- **Revisor híbrido:**
  - Antes da revisão, aplica correções triviais por comandos determinísticos configurados no repositório-alvo.
  - Revisa numa sessão própria, sem editar arquivos, e devolve um veredito estruturado.
  - Achados bloqueantes voltam para a mesma sessão do Dev.
- **Ao fim, a branch da frente é trazida para o repositório-alvo.** Só se acrescenta a branch: a working tree e as outras branches do repositório não são tocadas.
- **Gateway:** uma chave virtual por papel (Dev e Revisor no sandbox, Produto no host), todas com orçamento. O provisionamento falha se o preço do modelo não for conhecido, porque sem preço o orçamento não corta nada. Os segredos gerados localmente ficam num arquivo próprio, separado da configuração do provedor, e não são sobrescritos.

## Capabilities

### New Capabilities

- `front-graph`: o grafo de uma frente de trabalho, que abrange:
  - a entrada e as etapas;
  - as pausas humanas por `interrupt()`;
  - o checkpoint e a retomada após reinício;
  - o tratamento de falhas;
  - a entrega da branch e os estados finais.
- `product-agent`: as respostas às perguntas do Dev com base em fontes e a pré-revisão das specs contra o item e o resumo de decisões.
- `change-review`: o Revisor híbrido, com correções triviais determinísticas, revisão sem edição, veredito estruturado, devolução ao Dev e limite de voltas.
- `gateway-setup`: a preparação do gateway LiteLLM da fábrica, com segredos locais gerados num arquivo próprio, aliases de modelo por papel e verificação de preço.

### Modified Capabilities

- `agent-sandbox`: o sandbox pode ser reencontrado e reconectado pelo identificador da execução depois do reinício do orquestrador. A limpeza nunca remove um sandbox de frente em pausa. O provisionamento recusa um modelo cujo gasto não seria contabilizado.
- `agent-session-driver`: uma etapa pode terminar devolvendo a pergunta pendente e continuar depois, em outra chamada, quando a resposta chega de fora. O driver se reconecta a uma sessão em andamento sem reenviar o comando.

## Impact

- **Código novo:** `factory/` com pacote Python, `langgraph.json`, imagem do agente, compose do gateway, testes e README. O `spike/` não muda.
- **Dependências novas:**
  - `langgraph` 1.2.x;
  - `langgraph-cli[inmem]` 0.4.x, para o `langgraph dev`;
  - `httpx`, que o spike já usava.
- **Infraestrutura:** um gateway LiteLLM e um Postgres próprios da fábrica, num projeto compose separado e em outra porta, para conviver com o do spike.
- **Repositório-alvo:** recebe uma branch `factory/<run-id>` no fim da frente. O agente trabalha num clone dentro da pasta da execução, nunca no repositório original.
- **Externo:** o LangGraph Studio roda no navegador e conecta no servidor local. O envio de traces ao LangSmith fica desligado.
