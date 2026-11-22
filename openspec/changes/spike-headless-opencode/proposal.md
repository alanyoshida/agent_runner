# Proposal

## Why

A fábrica de software planejada (orquestrador LangGraph conduzindo agentes OpenCode pelo ciclo do OpenSpec) depende de uma hipótese ainda não testada: um agente OpenCode headless, dentro de um container, consegue levar um item de roadmap de `/opsx:propose` até `/opsx:apply` pela API HTTP, sem um humano no terminal, de forma confiável. Quase todas as decisões seguintes (grafo, frentes paralelas, HITL, UI) assumem que isso funciona, então vale confirmar com um experimento pequeno antes de construir o orquestrador.

O mesmo experimento responde às dúvidas técnicas que ficaram abertas na exploração: como distinguir "terminei" de "tenho uma dúvida", se as skills do OpenSpec usam a ferramenta de pergunta do OpenCode, e se o OpenCode funciona bem atrás de um gateway LiteLLM.

## What Changes

- Adiciona um sandbox de agente: um container descartável com `opencode serve`, o CLI do `openspec`, git e um repositório-alvo de brinquedo, com todas as permissões do OpenCode liberadas e sem a chave real do provedor de LLM.
- Adiciona um gateway LiteLLM local que guarda a chave real e entrega ao sandbox uma chave virtual com orçamento, criada ao subir o sandbox e revogada ao removê-lo.
- Adiciona um driver de sessão: envia um comando (`/opsx:propose`, `/opsx:apply`) a uma sessão do OpenCode, acompanha os eventos e classifica o resultado da etapa como concluída, pergunta pendente, incompleta, erro ou tempo esgotado.
- Adiciona a execução headless de uma change: leva um item de roadmap por propose e apply, confere cada etapa por artefatos (e não pelo chat) e grava um relatório da execução.
- Produz um documento de achados com evidências para cada dúvida técnica e os dados para a decisão de seguir ou não com o desenho atual.
- Fora do escopo: LangGraph, frentes paralelas, Revisor, Agregador, Agente de Produto, UI própria e Kubernetes. Eles ficam para changes posteriores.

## Capabilities

### New Capabilities

- `agent-sandbox`: ciclo de vida do ambiente isolado onde um agente OpenCode trabalha: provisionamento, prontidão, credenciais de LLM por chave virtual, isolamento e remoção.
- `agent-session-driver`: condução de uma sessão OpenCode pela API: envio de comandos, acompanhamento de eventos, classificação do resultado de uma etapa e resposta a perguntas do agente.
- `headless-change-run`: execução de um item de roadmap pelo ciclo OpenSpec (propose e apply) sem humano no terminal, com conferência por artefatos e relatório da execução.

### Modified Capabilities

Nenhuma. O projeto ainda não tem specs.

## Impact

- **Código novo**: diretório `spike/` com um pacote Python, arquivos Docker (imagem do agente, compose com LiteLLM e Postgres), um repositório-alvo de brinquedo e testes. Não há código existente a alterar.
- **Dependências**: Docker e Docker Compose, Python com `uv`, imagem do LiteLLM com versão fixa, Postgres (exigido pelas chaves virtuais do LiteLLM), OpenCode e OpenSpec instalados na imagem do agente.
- **Credenciais**: uma chave real de provedor de LLM, fornecida pelo usuário em um arquivo `.env` local não versionado e lida somente pelo LiteLLM.
- **Custo**: cada execução consome tokens do provedor; o orçamento da chave virtual limita o gasto por execução.
- **Máquina local**: já existem servidores `opencode serve` na porta 4096; o spike usa portas próprias e não os toca.
