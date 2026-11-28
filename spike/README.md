# orcspike

Spike da fábrica de software. Ele testa uma hipótese: um agente OpenCode headless, dentro de um container, consegue levar um item de roadmap de `/opsx:propose` até `/opsx:apply` pela API HTTP, sem uma pessoa no terminal.

O planejamento está na change [`spike-headless-opencode`](../openspec/changes/spike-headless-opencode/). As respostas às perguntas do spike ficam em [`FINDINGS.md`](FINDINGS.md).

## Como funciona

```
 orcspike (host)                       rede orcspike-net
 +-------------------+        +-------------------------------------+
 | run.py            |        |  sandbox (1 por execução)           |
 |  propose -> apply |  HTTP  |   opencode serve  (senha própria)   |
 |  conferências  ---+------->|   /workspace = repositório-alvo     |
 |  commits          | 127.0.0.1:porta livre                        |
 |  relatório        |        |   chave VIRTUAL do LiteLLM          |
 +---------+---------+        +------------------+------------------+
           | chave mestra                        | LLM
           v                                     v
 +-------------------+        +-------------------------------------+
 | LiteLLM :4400     |<-------+ litellm:4000 (mesma rede)           |
 | chave REAL        |        +-------------------------------------+
 | Postgres (chaves) |
 +-------------------+
```

- **`sandbox.py`**: cria a chave virtual e o container, espera o servidor responder, remove e limpa órfãos.
- **`session.py`**: o driver de sessão (envia comandos, registra eventos e classifica o resultado).
- **`checks.py`**: as conferências por artefatos, que rodam no sandbox por `docker exec` e não passam pelo agente.
- **`run.py`**: a sequência propose → apply, os commits, o relatório e o resumo de execuções repetidas.

## Preparar

Você precisa de Docker com Compose, `uv` e uma chave de provedor de LLM.

1. Crie o `.env` a partir do exemplo e preencha. Ele fica fora do git.

   ```bash
   cp spike/.env.example spike/.env
   ```

   - `LLM_PROVIDER_MODEL` e `LLM_PROVIDER_API_KEY`: o modelo, no formato do LiteLLM (`anthropic/claude-sonnet-5-5`, `openai/gpt-5`...), e a chave real do provedor.
   - `LLM_INPUT_COST_PER_TOKEN`, `LLM_OUTPUT_COST_PER_TOKEN` e `LLM_CACHE_READ_COST_PER_TOKEN`: o preço do modelo. São obrigatórios quando o LiteLLM não conhece o modelo; sem eles, o gasto fica zero e o orçamento por execução não corta nada. Para o OpenRouter, os valores estão no campo `pricing` de `https://openrouter.ai/api/v1/models`.
   - `LITELLM_MASTER_KEY` e `LITELLM_DB_PASSWORD`: valores aleatórios locais. O comando abaixo gera uma chave.

     ```bash
     python3 -c "import secrets; print('sk-' + secrets.token_urlsafe(32))"
     ```

     Não recrie o `.env` depois que o gateway já subiu: o banco guarda a senha da primeira vez, e uma senha nova impede o LiteLLM de conectar.

2. Suba o gateway e o banco:

   ```bash
   docker compose --env-file spike/.env -f spike/docker/compose.yaml up -d
   ```

   Ele fica pronto quando `curl -s http://127.0.0.1:4400/health/liveliness` responde. Depois de alterar o `.env`, recrie o container com `up -d --force-recreate litellm`.

3. Construa a imagem do sandbox:

   ```bash
   docker build -t orcspike-agent:0.1 -f spike/docker/Dockerfile.agent spike/docker
   ```

4. Instale as dependências Python:

   ```bash
   uv sync --project spike
   ```

## Rodar

Uma execução do item padrão (`fixtures/item.md`) no modo automático:

```bash
uv run --project spike orcspike run
```

| Opção | Efeito |
|---|---|
| `--item <arquivo>` | outro item de roadmap (front matter com `title` e corpo com a descrição) |
| `--mode interactive` | perguntas do agente aparecem no terminal para você responder |
| `--runs 3` | repete o item 3 vezes, cada vez num sandbox novo, e grava um resumo |
| `--model mock-model` | modelo falso do LiteLLM: testa o encanamento sem gastar tokens (a etapa termina como incompleta) |

Para remover sandboxes e chaves de execuções interrompidas:

```bash
uv run --project spike orcspike cleanup
```

## Ler o resultado

Cada execução grava em `spike/runs/<run-id>/`:

| Arquivo | Conteúdo |
|---|---|
| `report.md`, `report.json` | resultado de cada etapa, duração, perguntas, retomadas, chamadas de ferramenta, tokens, custo e resultado final; gravado também quando falha |
| `events.jsonl` | eventos da sessão em ordem (formato abaixo) |
| `workspace/` | o repositório-alvo como o agente deixou, com a branch `orcspike/<run-id>` e um commit por etapa conferida |

Execuções repetidas gravam também `spike/runs/batch-<id>/summary.md` e `summary.json`.

## Resultados de uma etapa

O driver classifica o fim de cada etapa em exatamente um resultado (`Outcome` em `session.py`):

| Resultado | Quando |
|---|---|
| `concluida` | a sessão ficou ociosa (`session.idle`) **e** a conferência da etapa passou |
| `pergunta_pendente` | o agente emitiu `question.asked`; sem respondedor, a etapa para aqui |
| `incompleta` | a sessão ficou ociosa, não há pergunta e a conferência falhou (o agente parou antes de terminar ou perguntou em texto) |
| `erro` | `session.error` (inclusive orçamento esgotado), pedido de permissão (`permission.asked`) ou falha no envio do comando |
| `tempo_esgotado` | o tempo de execução **ativa** passou do limite; a sessão é abortada. O tempo esperando resposta não conta |

Com respondedor, uma pergunta é respondida na mesma sessão e a etapa continua. Uma etapa `incompleta` recebe a instrução de continuar até `ORCSPIKE_MAX_RESUMES` vezes.

As conferências (`checks.py`) são:

- **propose**: existe uma change ativa, `openspec status` dá todos os artefatos de planejamento como prontos e `openspec validate` passa.
- **apply**: todas as tarefas da change estão marcadas e `python -m pytest` passa no workspace.

## Formato de `events.jsonl`

Uma linha JSON por evento da sessão, na ordem em que chegaram:

```json
{"t": 1795384090.33, "step": "propose", "event": {"id": "evt_...", "type": "message.part.updated", "properties": {"sessionID": "ses_...", "part": {"type": "tool", "...": "..."}}}}
```

- `t`: horário de recebimento, em segundos Unix.
- `step`: a etapa (`propose` ou `apply`).
- `event`: o evento como o OpenCode enviou em `GET /event`. Só entram eventos da sessão da execução. `message.part.delta`, `server.heartbeat`, `plugin.added` e `catalog.updated` ficam de fora, porque o texto completo já chega em `message.part.updated`.

Os tipos que importam são `session.idle`, `session.error`, `question.asked`, `permission.asked`, `message.updated` (papel de cada mensagem) e `message.part.updated`. As partes podem ser `text`, `tool` (chamada de ferramenta) ou `step-finish` (com os tokens).

## Fatos da API do OpenCode 1.19.5 usados aqui

- Os comandos do OpenSpec aparecem em `GET /command` como `opsx-propose`, `opsx-apply`... depois de `openspec init --tools opencode`.
- `POST /session/{id}/command` é síncrono: só responde quando o agente termina. Por isso o driver o envia numa thread e decide o fim da etapa pelos eventos.
- Um comando inexistente dá HTTP 500 e `session.error`. O driver confere `GET /command` antes de enviar.
- A ferramenta de pergunta só existe com `OPENCODE_ENABLE_QUESTION_TOOL=1`, que a imagem define.
- `OPENCODE_SERVER_PASSWORD` ativa autenticação básica (usuário `opencode`).

## Sondas

`probes/q3_question_channel.py` roda só o propose de um item ambíguo (`fixtures/item-ambiguous.md`) para ver se o agente pergunta pela ferramenta ou em texto. Gasta tokens do modelo real.

```bash
uv run --project spike python spike/probes/q3_question_channel.py 2
```

## Testes

```bash
uv run --project spike pytest spike -m "not docker and not litellm"   # unitários, sem infraestrutura
uv run --project spike pytest spike                                   # inclui integração (Docker + LiteLLM)
```

Os testes de integração usam o `mock-model` e não gastam tokens. As evidências que eles produzem ficam em `spike/runs/evidence/`.
