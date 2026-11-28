# factory

Fábrica de software v0. Uma **frente de trabalho** é um grafo LangGraph que leva um item de roadmap a uma branch pronta para integrar. O caminho é este:

1. Dev propose.
2. O Agente de Produto responde às perguntas do Dev e faz a pré-revisão.
3. Você aprova as specs.
4. Dev apply.
5. O Revisor híbrido revisa, em até 3 voltas.

O agente (OpenCode) trabalha num sandbox Docker e acessa o modelo pelo gateway LiteLLM, com uma chave virtual por papel.

O planejamento está na change [`add-front-graph`](../openspec/changes/add-front-graph/). As verificações que decidiram o desenho ficam em [`NOTES.md`](NOTES.md).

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

   O `init` cria `factory/.secrets.env` (chave mestra do gateway e senha do banco, com permissão 600) só se ele não existir. Recriar o `.env` a partir do exemplo não mexe nos segredos.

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

4. Confira tudo:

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
   uv run --project factory langgraph dev --config factory/langgraph.json --no-browser
   ```

   A API local fica em `http://127.0.0.1:2024`. O envio de traces ao LangSmith fica desligado no `langgraph.json`.

3. Abra o Studio em `https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024`, escolha o grafo `frente` e preencha:

   | Campo | O que é |
   |---|---|
   | `item` | o item de roadmap em Markdown, com front matter `title` (e opcionalmente `id`) e a descrição no corpo. Veja `factory/fixtures/item.md` |
   | `resumo_decisoes` | o resumo de decisões do explore. Pode ficar vazio: o Agente de Produto passa a usar só o item |
   | `repositorio` | o caminho do repositório-alvo |

   **Atenção à privacidade.** A página do Studio carrega ferramentas de analytics e gravação de sessão de terceiros (veja `NOTES.md`, seção 1.5). O conteúdo que ela exibe, como specs e perguntas, pode sair da sua máquina por elas. Se isso não for aceitável para um repositório, use a API local, descrita abaixo, em vez do Studio.

   **Sem o Studio.** O mesmo fluxo pela API local:

   ```bash
   T=$(curl -s -X POST localhost:2024/threads -H 'content-type: application/json' -d '{}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["thread_id"])')
   curl -s -X POST localhost:2024/threads/$T/runs/wait -H 'content-type: application/json' \
     -d "$(python3 -c 'import json;print(json.dumps({"assistant_id":"frente","input":{"item":open("factory/fixtures/item.md").read(),"resumo_decisoes":"","repositorio":"/tmp/alvo-todo"}}))')"
   ```

   Para ver o que está pendente, use `curl -s localhost:2024/threads/$T/state`, campo `tasks[].interrupts`. Para responder:

   ```bash
   curl -s -X POST localhost:2024/threads/$T/runs/wait -H 'content-type: application/json' -d '{"assistant_id":"frente","command":{"resume":{"decisao":"aprovar"}}}'
   ```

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

Toda interrupção traz `tipo`, `contexto`, `respostas_aceitas` e `exemplo`. Uma resposta inválida é recusada: a mesma interrupção volta com o campo `resposta_recusada`, que explica o motivo.

| `tipo` | Quando | Respostas |
|---|---|---|
| `pergunta` | o Dev perguntou algo que o Agente de Produto não achou no item nem no resumo | `{"respostas": [["Opção"], ["texto livre"]]}`: uma lista por pergunta "aguardando você", na ordem. As perguntas já respondidas pelo Produto aparecem com a resposta e a fonte |
| `aprovacao_specs` | o propose foi conferido e o Produto fez a pré-revisão. O contexto traz a proposal, as specs e as divergências | `{"decisao": "aprovar"}`, `{"decisao": "ajustar", "orientacao": "..."}` ou `{"decisao": "rejeitar"}` |
| `revisao_esgotada` | o Revisor devolveu a implementação pela 3ª vez | `{"decisao": "aceitar"}`, `{"decisao": "mais_uma_volta", "orientacao": "..."}` ou `{"decisao": "abandonar"}` |
| `falha_etapa` | uma etapa terminou em erro, tempo esgotado ou incompleta. `orcamento_esgotado` indica falta de orçamento | `{"decisao": "tentar_de_novo", "orientacao": "(opcional)"}` ou `{"decisao": "abandonar"}` |

## Resultado de uma frente

Tudo fica em `factory/runs/<run-id>/`:

| Arquivo | Conteúdo |
|---|---|
| `report.md`, `report.json` | estado final, etapas (resultado, tempo ativo, ferramentas, tokens), commits, perguntas e respostas com a origem (Produto ou humano), pré-revisão, voltas de revisão, decisões humanas e gasto por papel |
| `events.jsonl` | eventos das sessões do agente, no formato do spike |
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
uv run --project factory pytest factory -m "not docker and not litellm"
```

Os de integração precisam do gateway da fábrica e da imagem do agente. Eles usam o `mock-model` e não gastam tokens:

```bash
uv run --project factory pytest factory
```

As sondas (`factory/probes/`) registram em `NOTES.md` os fatos que decidiram o desenho. `opencode_api.py` e `product_real.py` gastam alguns centavos do modelo real. `devserver_e2e.py` roda a frente no `langgraph dev` com o `mock-model`.
