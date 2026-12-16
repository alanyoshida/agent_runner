# ORCstrator

[![status](https://img.shields.io/badge/status-v0%20experimental-orange)](factory/README.md)
[![licença](https://img.shields.io/badge/licen%C3%A7a-MIT-yellow)](LICENSE)
[![site](https://img.shields.io/badge/site-GitHub%20Pages-222222?logo=githubpages&logoColor=white)](https://alanyoshida.github.io/agent_runner/)
[![Python](https://img.shields.io/badge/python-3.14-3776AB?logo=python&logoColor=white)](factory/.python-version)
[![uv](https://img.shields.io/badge/uv-0.13-DE5FE9?logo=uv&logoColor=white)](https://docs.astral.sh/uv/)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.2-1C3C3C?logo=langchain&logoColor=white)](https://github.com/langchain-ai/langgraph)
[![LiteLLM](https://img.shields.io/badge/LiteLLM-v1.83.14-4B32C3)](https://github.com/BerriAI/litellm)
[![OpenCode](https://img.shields.io/badge/OpenCode-1.19.5-111111)](https://opencode.ai)
[![OpenSpec](https://img.shields.io/badge/OpenSpec-1.15.0-0A7EA4)](https://github.com/Fission-AI/OpenSpec)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](factory/docker/compose.yaml)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)](factory/docker/compose.yaml)
[![Keycloak](https://img.shields.io/badge/Keycloak-26.4%20OIDC-4D4D4D?logo=keycloak&logoColor=white)](factory/docker/keycloak/)
[![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](factory/ui/package.json)
[![Agent Protocol](https://img.shields.io/badge/Agent%20Protocol-0.1.6-555555)](https://github.com/langchain-ai/agent-protocol)

Orquestrador de agentes de código (OpenCode) sobre LangGraph. Hoje ele traz uma **fábrica de software**: um item de roadmap entra, agentes escrevem as specs e o código num sandbox Docker, uma pessoa aprova nos pontos de decisão, e sai uma branch pronta para integrar.

Site: <https://alanyoshida.github.io/agent_runner/> (vantagens, arquitetura e um tour com telas de uma execução real).

## Arquitetura

```mermaid
flowchart TB
    pessoa(["Operador no navegador"])

    subgraph entrada["Entrada · só 127.0.0.1"]
        direction LR
        subgraph local["Interface local · uma pessoa"]
            direction LR
            ui["factory ui<br/>:8710"] --> lgdev["langgraph dev<br/>:2024"]
        end
        subgraph time["Servidor de execuções · time"]
            direction LR
            serve["factory serve<br/>:4420 · painel + API"]
            sdb[("Postgres :4421<br/>checkpoints e eventos")]
            kc["Keycloak<br/>OIDC"]
            serve --- sdb
            serve -. valida login .- kc
        end
    end

    subgraph motor["Execução · host"]
        direction LR
        grafo{{"Grafo da frente<br/>LangGraph"}}
        produto["Agente de Produto<br/>chamada direta, sem ferramentas"]
        runs[("factory/runs/run-id<br/>clone, relatório, sessões")]
        alvo[("Repositório-alvo")]
        grafo --> produto
        alvo -- clone --> runs
        runs -- "branch factory/run-id" --> alvo
    end

    subgraph net["Docker · rede orcfactory-net"]
        direction LR
        sandbox["Sandbox da frente<br/>opencode serve + OpenSpec<br/>Dev e Revisor"]
        litellm["Gateway LiteLLM :4410<br/>chave virtual por papel"]
        ldb[("Postgres<br/>chaves e gastos")]
        sandbox -- chave virtual --> litellm
        litellm --- ldb
    end

    llm(["Provedor de LLM"])

    pessoa --> ui
    pessoa --> serve
    lgdev --> grafo
    serve --> grafo
    grafo -- "sessões por HTTP,<br/>conferências por docker exec" --> sandbox
    runs -- "volume /workspace" --- sandbox
    grafo -- "chave mestra: cria e revoga chaves" --> litellm
    produto -- chave virtual --> litellm
    litellm -- chave real --> llm
```

- **Dois jeitos de entrar, um grafo só.** A interface local fala com o `langgraph dev`; o painel é servido pelo `factory serve`, que guarda tudo em Postgres e exige login. Os dois executam o mesmo grafo da frente.
- **O sandbox não vê a chave real.** Ele só alcança o gateway pela rede `orcfactory-net`, com as chaves virtuais do Dev e do Revisor. Cada chave tem orçamento e é revogada no fim da frente. O container roda sem capabilities, com CPU, memória e processos limitados.
- **O alvo só recebe uma branch.** O agente trabalha num clone em `factory/runs/<run-id>/workspace`, montado no sandbox. No fim, a frente traz a branch `factory/<run-id>` para o repositório-alvo, sem mexer nas outras.

## Como funciona

Uma **frente de trabalho** é um grafo LangGraph:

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

- **Sandbox por frente.** O agente roda num container próprio, num clone do repositório-alvo. O repositório original só recebe a branch `factory/<run-id>` no fim.
- **Gateway LiteLLM.** Cada papel (Dev, Revisor, Produto) tem uma chave virtual, com modelo e orçamento próprios. A chave real do provedor nunca entra no sandbox.
- **Conferência por artefato.** Uma etapa só conta como concluída quando os arquivos provam: a change passa no `openspec validate`, as tarefas estão marcadas e os testes passam. O que o agente diz não basta.
- **Pausa humana sem custo de tempo.** O sandbox fica de pé durante a pausa e o tempo parado não conta no limite da etapa. Se o servidor reiniciar, a frente continua de onde parou, sem reenviar comandos.

## Duas formas de operar

| | Interface local | Servidor de execuções e painel |
|---|---|---|
| Para quem | uma pessoa, na própria máquina | um time |
| Como sobe | `langgraph dev` + `factory ui` | `factory serve` |
| Endereço | `127.0.0.1:8710` (API em `:2024`) | `127.0.0.1:4420` |
| Login | nenhum (autor `local`) | OIDC no Keycloak, com papel `factory-operator` |
| Estado | em memória do `langgraph dev` | Postgres |
| API | LangGraph local | recorte do Agent Protocol 0.1.6 |

As duas não carregam nada de terceiros no navegador e escutam só em loopback.

## Começo rápido

Precisa de Docker com Compose, [`uv`](https://docs.astral.sh/uv/), Node 24 e uma chave de provedor de LLM.

```bash
cp factory/.env.example factory/.env
```

```bash
uv run --project factory factory gateway init
```

```bash
uv run --project factory factory gateway up
```

```bash
docker build -t orcfactory-agent:0.1 -f factory/docker/Dockerfile.agent factory/docker
```

```bash
npm --prefix factory/ui ci && npm --prefix factory/ui run build
```

```bash
uv run --project factory factory doctor
```

Depois, em dois terminais:

```bash
uv run --project factory langgraph dev --config factory/langgraph.json --no-browser --no-reload
```

```bash
uv run --project factory factory ui
```

Abra `http://127.0.0.1:8710` e crie uma frente. Para ter um alvo de teste, use `uv run --project factory factory toy-repo <caminho>`.

O passo a passo completo, com o preenchimento do `.env`, o servidor com Keycloak, as interrupções e a API, está em [`factory/README.md`](factory/README.md).

## Portas

| Porta | Serviço |
|---|---|
| `4410` | gateway LiteLLM da fábrica (projeto compose `orcfactory`) |
| `2024` | `langgraph dev` |
| `8710` | interface local |
| `4420` | servidor de execuções e painel |
| `4421` | Postgres do servidor |
| `4430` | Keycloak de desenvolvimento (realm `factory-dev`) |
| `4400` | gateway do spike (projeto `orcspike`) |

## Estrutura do repositório

| Pasta | O que tem |
|---|---|
| [`factory/`](factory/) | a fábrica: grafo da frente, sandbox, gateway, servidor, CLI `factory` e testes |
| [`factory/ui/`](factory/ui/) | interface local (React, grafo com React Flow) |
| [`factory/panel/`](factory/panel/) | painel do servidor de execuções |
| [`factory/docker/`](factory/docker/) | compose do gateway, Postgres e Keycloak; imagem do agente |
| [`factory/NOTES.md`](factory/NOTES.md) | verificações que decidiram o desenho |
| [`spike/`](spike/) | spike que provou o OpenCode headless num container ([`FINDINGS.md`](spike/FINDINGS.md)) |
| [`openspec/`](openspec/) | specs vigentes e changes, no fluxo [OpenSpec](https://github.com/Fission-AI/OpenSpec) |

## Planejamento

O projeto é planejado com OpenSpec. As specs vigentes ficam em [`openspec/specs/`](openspec/specs/). As changes já entregues ficam em [`openspec/changes/archive/`](openspec/changes/archive/):

1. `spike-headless-opencode`: agente OpenCode headless num container, de propose a apply.
2. `add-front-graph`: a frente de trabalho como grafo LangGraph, com Agente de Produto e Revisor.
3. `add-run-server-and-panel`: servidor de execuções, painel e login OIDC.
4. `add-local-ui`: interface local com grafo ao vivo, chat dos agentes e formulários de pausa.

Próximos passos: fluxos declarados em YAML (topologia como dado), agendamento de execuções, canvas de edição e engajamentos com escopo de rede imposto pelo sandbox.

## Testes

Unitários, sem infraestrutura:

```bash
uv run --project factory pytest factory -m "not docker and not litellm and not postgres and not keycloak"
```

Os marcadores `docker`, `litellm`, `llm`, `postgres` e `keycloak` separam os testes que precisam de infraestrutura ou de um LLM real. Veja [`factory/README.md`](factory/README.md#testes).

## Licença

[MIT](LICENSE).
