# Design

## Context

A motivação está em `proposal.md`. Os requisitos estão nas specs desta change.

O que existe hoje:

- **`spike/` (orcspike).** Faz propose → apply em linha reta, num processo de terminal:
  - `sandbox.py`: container por execução, chave virtual e limpeza por marcador de PID.
  - `session.py`: `SessionDriver.run_step` com SSE numa thread, relógio de tempo ativo e respondedor injetado.
  - `checks.py`: conferências de propose e apply por `openspec status/validate/instructions` e `pytest`.

  O `spike/` fica congelado.
- **Gateway do spike.** O LiteLLM v1.83.14 e o Postgres 17 rodam no projeto compose `orcspike`, porta 4400.
- **Achados do spike que restringem este design** (`spike/FINDINGS.md`, implicações 1–7):
  - O agente só usa a ferramenta de pergunta quando a instrução manda esclarecer.
  - O rótulo "suposição" não é confiável.
  - O preço do modelo precisa estar no gateway.
  - O `.env` único é frágil.

Fatos verificados no OpenCode 1.19.5, pela descrição em `GET /doc`:

| Endpoint | O que oferece |
|---|---|
| `GET /session/status` | o estado de cada sessão: `idle`, `busy` ou `retry` |
| `GET /question` | as perguntas pendentes |
| `GET /session/{id}/message` | o histórico da sessão |
| `POST /session/{id}/prompt_async` | responde na hora (204); aceita `messageID` do cliente (padrão `^msg`), `model` e `tools` (liga e desliga ferramentas por mensagem) |
| `POST /session/{id}/command` | é síncrono e também aceita `messageID` |

LangGraph 1.2.x e `langgraph-cli` 0.4.x são as versões atuais no PyPI. O `langgraph dev` serve o grafo com um checkpointer local, persistido em disco, e o Studio conecta nele.

## Goals / Non-Goals

**Goals:**

- Uma frente completa como grafo LangGraph, operável pelo Studio, conforme as specs.
- Nenhuma ação externa repetida por causa de reexecução de nó ou reinício do servidor: comando enviado duas vezes, resposta entregue duas vezes ou commit duplicado.
- Código testável sem LLM: grafo, nós e roteamento com fakes; o encanamento com o `mock-model`.

**Non-Goals:**

- Orquestrador/explore, Planejador, ondas, frentes paralelas, Agregador, archive e PR.
- UI própria. O Studio cobre o v0.
- Kubernetes, git remoto, checkpointer em Postgres e várias frentes por processo com controle de concorrência.
- Reescrever o spike ou migrar as execuções dele.

## Decisions

### D1. Pacote novo `factory/`, copiando e adaptando o spike

O pacote `factory/` tem `pyproject` próprio, `uv` e Python 3.14. `sandbox`, `session` e `checks` são copiados do spike e adaptados, sem import cruzado.

- *Alternativa: importar `orcspike`.* Acoplaria o v0 a um código que deve ficar congelado e que tem pontos que vão mudar (seed por cópia, um provedor só, marcador por PID).

Layout:

```
factory/
  pyproject.toml  langgraph.json  README.md  .env.example
  docker/   compose.yaml  litellm.config.yaml  Dockerfile.agent  opencode.json  entrypoint.sh
  src/factory/
    config.py  gateway.py  sandbox.py  session.py  checks.py  gitops.py
    product.py  review.py  report.py  cli.py
    graph/  state.py  nodes.py  build.py
  tests/  (unitários)   tests/integration/  (Docker + LiteLLM, mock-model)
  fixtures/ toy-repo/  item.md  resumo.md
```

O `langgraph.json` aponta `graphs.frente` para o módulo `factory.graph.build:graph` (o pacote está instalado no venv, então funciona de qualquer diretório). O `env` dele define só `LANGSMITH_TRACING=false` e o limite de tempo dos jobs, sem segredos. As configurações da fábrica são lidas pelo `config.py` a partir de arquivos, não do ambiente do servidor do grafo. Assim, a chave do provedor nunca entra no processo do grafo.

### D2. Grafo: nós curtos, nós de espera reentrantes e nós de decisão só com `interrupt()`

```
validar_entrada → provisionar → dev_preparar(propose) → dev_enviar → dev_acompanhar
dev_acompanhar ─ pergunta  → produto_responder ─ tudo respondido → dev_responder → dev_acompanhar
                                               └ escalada → humano_pergunta → dev_responder
               ─ concluída → commit ─ propose/ajuste → produto_prerevisao → humano_specs
                                    └ apply/correção  → trivial → revisor_preparar → revisor_enviar
                                                        → revisor_acompanhar → veredito
               ─ falha     → humano_falha ─ tentar de novo → dev_preparar(continuar) → …
                                          └ abandonar → encerrar(falha)
humano_specs  ─ aprovar → dev_preparar(apply) │ ajustar → dev_preparar(ajuste) │ rejeitar → encerrar(abandonada)
veredito      ─ aprovada → entregar → encerrar(pronta)
              ─ devolvida, voltas < 3 → dev_preparar(correção)
              ─ devolvida, voltas = 3 → humano_revisao ─ aceitar → entregar
                                                        ├ mais uma volta → dev_preparar(correção)
                                                        └ abandonar → encerrar(abandonada)
```

Três regras sustentam o grafo:

- **Nós de decisão `humano_*`.** Não fazem nada além de montar o payload, chamar `interrupt()` e validar a resposta. Uma resposta inválida chama `interrupt()` de novo com o motivo, no padrão de validação em laço do LangGraph. Como o LangGraph reexecuta o nó inteiro na retomada, esses nós não podem ter efeito externo antes do `interrupt()`.
- **Efeitos externos em nós próprios, depois do checkpoint da decisão.** Enviar mensagem, responder pergunta, commitar e entregar branch ficam em nós separados, e cada um é idempotente (D3).
- **Um único `dev_acompanhar`, parametrizado pela etapa.** `state.etapa` vale propose, ajuste, apply, correção ou continuar. A etapa escolhe a conferência: propose e ajuste usam a de propose; apply, correção e continuar usam a de apply.

- *Alternativa: um subgrafo por etapa.* Repetiria o tratamento de pergunta e de falha em cada um, e o desenho da frente no Studio ficaria fragmentado.

### D3. Envio idempotente: `messageID` com sufixo determinístico

O `dev_preparar` monta o texto da mensagem e uma chave de envio (`run_id`, etapa e tentativa), e os dois vão para o estado. Depois desse nó vem um checkpoint.

O `dev_enviar` gera o `messageID` **na hora do envio**. O prefixo de tempo é o atual, no formato crescente do OpenCode, e os 14 caracteres finais são derivados da chave de envio. Antes de enviar, ele procura em `GET /session/{id}/message` uma mensagem cujo ID termine com esse sufixo:

- se achar, não envia nada;
- se não achar, envia por `prompt_async`.

Assim, reexecutar o nó ou reiniciar o servidor não reenvia o comando.

Por que o ID não é gerado antes e salvo no estado: a tarefa 1.1 mostrou que o servidor não deduplica `messageID`, e que o OpenCode ordena as mensagens pelo ID. Um ID gerado cedo e enviado depois de um reinício ficaria "mais antigo" que a última resposta do agente (`NOTES.md`, 1.1).

O comando do OpenSpec vai pelo `prompt_async`, com o template obtido em `GET /command` expandido no host (`$ARGUMENTS`). Ele não vai pelo `/command`, que é síncrono: se o cliente desconectar no meio, não está claro se o OpenCode aborta a execução. O `prompt_async` volta na hora e a execução segue no servidor.

- *Alternativa: `/command` numa thread, como no spike.* Fica como plano B se a tarefa de verificação mostrar que o template expandido não se comporta como o comando.

A resposta a perguntas segue a mesma regra. O `dev_responder` consulta `GET /question` antes de enviar e não responde a uma pergunta que já não está pendente.

### D4. Acompanhamento reentrante

O `dev_acompanhar` reconstrói o driver a partir do estado: `run_id`, `session_id` e etapa. As credenciais ficam em `runs/<run_id>/sandbox.json`, com permissão 600 (D7). A sequência é:

1. assina o SSE `/event`;
2. só depois consulta `GET /session/status` e `GET /question`, para não perder um evento entre a consulta e a assinatura;
3. classifica conforme o estado da sessão:
   - pergunta pendente → `pergunta_pendente`;
   - `idle` → roda a conferência;
   - ocupada → acompanha os eventos.

O relógio de tempo ativo e as retomadas vêm do `session.py` do spike. As contagens acumuladas entre chamadas (tempo ativo, ferramentas, tokens, retomadas) ficam no estado. O progresso é publicado com `get_stream_writer()`, no modo de stream `custom`, que o Studio exibe.

### D5. Mensagem do Dev

O propose recebe o item, o resumo de decisões e um preâmbulo da fábrica, que inverte o do spike. As dúvidas de requisito que o item e o resumo não respondem são perguntadas pela ferramenta de pergunta, agrupadas e com opções. As decisões técnicas, o agente toma sozinho e registra no `design.md`.

O apply, o ajuste e a correção usam a mesma sessão do Dev, para aproveitar o cache (implicação 6). Ajuste e correção chegam como prompt com a orientação ou os achados.

### D6. Agente de Produto no host, com citação conferida

O `product.py` chama o LiteLLM do host com `/v1/chat/completions`, alias `factory-product`, a chave virtual do Produto e `response_format: json_object`. Não há OpenCode nem ferramentas nessa chamada.

**Fontes.** São três: o item, o resumo e as **decisões humanas já tomadas na frente**. As decisões humanas são as respostas de origem "humano" do registro de perguntas e as orientações de "ajustar" da aprovação das specs, montadas por `format_decisions`. As respostas do próprio Produto não viram fonte. Sem a terceira fonte, a pré-revisão apontava como "decisão sem fonte" o que a pessoa tinha acabado de responder (`NOTES.md`, "Decisões humanas como fonte").

**Para as perguntas.** A entrada é o item, o resumo, as decisões humanas e as perguntas com as opções. A saída, por pergunta, é uma destas:

- `{"acao": "responder", "resposta": [...], "citacao": "..."}`
- `{"acao": "escalar", "motivo": "..."}`

O host confere a citação: depois de normalizar espaços e caixa, ela precisa ser substring de uma das três fontes. Se não for, a pergunta é escalada. É essa conferência determinística que faz valer a regra "só responde com fonte", em vez de confiar no modelo.

**Para a pré-revisão.** A entrada é o item, o resumo, as decisões humanas e os artefatos da change, lidos do workspace no host. A saída é o veredito e a lista de divergências, com os tipos da spec.

**Respostas inválidas.** Uma resposta fora do formato recebe uma nova tentativa. Se falhar de novo, aplica-se o comportamento conservador da spec.

**Custo por chamada.** Na segunda frente real, uma pré-revisão gerou 131 mil tokens de raciocínio em 5 minutos, a US$ 0,079, e passou do tempo limite (`NOTES.md`, "Custo da pré-revisão"). Por isso, toda chamada do Produto leva `max_tokens` (padrão 8.000) e `reasoning` no formato do OpenRouter (`low` por padrão; `off`; ou vazio, para não enviar o parâmetro em outros provedores).

Tempo esgotado e resposta cortada (`finish_reason: length`) ganham uma nova tentativa. Orçamento esgotado não ganha.

Sobre o `reasoning_effort` do LiteLLM: com o modelo configurado como `deepseek/...` apontando para o OpenRouter, ele não teve efeito.

- *Alternativa: Agente de Produto como sessão OpenCode.* Ele não precisa de ferramentas, e uma chamada direta é mais barata e determinística de validar.

### D7. Sandbox, chaves e reconexão

**Workspace.** É um `git clone --no-hardlinks` do repositório-alvo em `runs/<run_id>/workspace`. A branch é `factory/<run_id>`, a partir do HEAD do alvo. O entrypoint deixa de copiar um seed. Se faltarem os comandos `opsx-*` do OpenCode, ele os gera e põe os arquivos gerados em `.git/info/exclude` do clone, para não irem nos commits.

**Repositório-alvo sem OpenSpec.** O `validar_entrada` recusa, sem criar nada.

**Chaves.** São três chaves virtuais com `metadata.run_id` e `metadata.role`, e o orçamento de cada papel vem da configuração:

| Papel | Onde roda | Como chega |
|---|---|---|
| `dev` | sandbox | provedor `litellm-dev` no `opencode.json` |
| `review` | sandbox | provedor `litellm-review` no `opencode.json` |
| `product` | host | só o host a usa |

A sessão do Revisor escolhe o provedor de review pelo campo `model` do `prompt_async`. Assim o gasto sai por papel sem precisar de um sandbox por papel.

**Preço.** Antes do `docker run`, o provisionamento lê `/model/info` do gateway e falha se `input_cost_per_token` ou `output_cost_per_token` de algum alias for zero ou estiver ausente.

**Reconexão.** O `runs/<run_id>/sandbox.json` (600) guarda o container, a porta, a senha do servidor e as três chaves. O estado do grafo guarda só o `run_id`. O nome e o rótulo do container usam o `run_id`, que permite reencontrá-lo.

**Limpeza.** O marcador por PID do spike não serve, porque uma frente em pausa não tem processo esperando. A limpeza lê `runs/<run_id>/final.json`, gravado pelo `encerrar`, e só remove um sandbox se esse arquivo existir ou se a pasta da execução não existir.

### D8. Revisor

**Correções triviais.** O `trivial` lê `[review] trivial_fixes = [...]` de `.factory.toml` na raiz do alvo, com `tomllib` da biblioteca padrão. Executa os comandos no sandbox por `docker exec` e refaz a conferência do apply. Se a conferência passar, commita; se falhar, descarta com `git checkout -- . && git clean -fd`, restrito ao que os comandos mudaram, e registra.

**Sessão do Revisor.** É uma sessão nova a cada volta, com as ferramentas `edit`, `write` e `apply_patch` desligadas por `tools`. O Revisor ainda pode rodar `bash`, por exemplo para os testes, e por isso existe a guarda seguinte. Depois da sessão, o `veredito` confere o `git status` e descarta qualquer alteração.

**Veredito.** É um bloco JSON na última mensagem do Revisor, extraído e validado no host. Uma falha leva a uma nova volta de revisão; se falhar de novo, vira falha de etapa.

- *Alternativa: arquivo de veredito no workspace.* Exigiria deixar a escrita ligada.
- *Alternativa: `format: json_schema` do OpenCode.* Fica como melhoria se a verificação mostrar que funciona através do LiteLLM.

**Devolução.** O Revisor sempre devolve achados ao Dev. Ele nunca corrige por LLM.

### D9. Interrupções: payload e respostas

O payload de toda interrupção tem esta forma:

```json
{"tipo": "aprovacao_specs | pergunta | revisao_esgotada | falha_etapa",
 "contexto": { ... },
 "respostas_aceitas": [ ... ],
 "exemplo": { ... }}
```

As respostas são JSON simples:

- `{"decisao": "aprovar"}`
- `{"decisao": "ajustar", "orientacao": "..."}`
- `{"respostas": [["Mensal"], ["..."]]}`, para perguntas

O contexto da aprovação traz os caminhos dos artefatos e o conteúdo do `proposal.md` e das specs. Assim dá para ler e decidir sem sair do Studio.

### D10. Entrega

O `entregar` roda `git fetch <clone> factory/<run_id>:factory/<run_id>` no repositório-alvo, que acrescenta a ref sem mexer na working tree. Antes, ele confere se a branch já existe. Se existir, não sobrescreve e registra no relatório.

O `encerrar` é o único ponto que:

- remove o sandbox e revoga as chaves;
- lê o gasto por papel, com o `settled_spend` do spike;
- grava o `report.md`/`report.json` e o `final.json`.

### D11. Gateway e segredos

O compose da fábrica usa o projeto `orcfactory`, porta `127.0.0.1:4410`, e as mesmas imagens com digest do spike. A configuração do provedor fica em `factory/.env` (modelo, chave e preços, mais um modelo e um preço opcionais por papel). Os segredos ficam em `factory/.secrets.env` (chave mestra e senha do banco).

O `factory gateway init` só cria o `.secrets.env` se ele não existir. O `factory gateway up` chama `docker compose --env-file .env --env-file .secrets.env`. O `factory doctor` confere a saúde do gateway, o preço de cada alias e a imagem do agente.

O `litellm.config.yaml` define `factory-dev`, `factory-review`, `factory-product` e `mock-model`.

### D12. Testes

**Unitários.** O grafo é compilado com `InMemorySaver` e com fakes do sandbox, do driver, do produto e do revisor, injetados por uma fábrica de dependências. A retomada usa `Command(resume=...)`. Os testes cobrem:

- cada rota do diagrama;
- resposta inválida;
- reexecução de nó sem duplicar envio;
- reinício simulado, compilando um grafo novo sobre o mesmo checkpointer.

O `product.py` é testado com respostas de modelo gravadas e a conferência de citação.

**Integração.** Usa o `mock-model` (provisionar, reconectar, `prompt_async` com `messageID`, limpeza preservando a frente em pausa).

**Ponta a ponta real.** É manual pelo Studio com o toy-repo e um item ambíguo.

## Risks / Trade-offs

- **[O Studio exige login no LangSmith ou envia dados para fora]**
  - O trace fica desligado no `langgraph.json`, e uma tarefa confere o que sai da máquina.
  - Se o login for obrigatório, o grafo continua operável pelo SDK; uma CLI mínima de responder interrupções fica como plano B, a decidir com você.
- **[`messageID` do cliente fora do formato que o OpenCode ordena]**
  - Uma tarefa de verificação vem antes do driver: gerar o ID no formato crescente e conferir a ordem no histórico.
  - Se não funcionar, o plano B é consultar a última mensagem do usuário antes de enviar e comparar pelo texto.
- **[Template expandido ≠ comando]**
  - Uma tarefa compara o propose por `prompt_async` com o do spike.
  - O plano B é o `/command` numa thread (D3).
- **[Nó longo no `langgraph dev`]**
  - O limite de tempo dos jobs em segundo plano pode cortar um apply de 30 minutos. O limite é definido no `env` do `langgraph.json`, e uma tarefa confere.
  - Se o nó for cortado, o D4 reconecta sem perder o trabalho.
- **[Checkpointer do `langgraph dev` é de desenvolvimento]**
  - Perder a pasta `.langgraph_api/` perde as frentes.
  - Aceitável no v0. Os commits por etapa e o `sandbox.json` permitem inspeção manual. O Postgres fica para depois.
- **[Agente de Produto cita trecho correto e responde errado]**
  - A citação prova a fonte, não a interpretação. A resposta e a citação ficam registradas e visíveis na aprovação das specs.
- **[Revisor com `bash` pode escrever]**
  - A guarda de `git status` descarta as alterações. Escrita fora do repositório, como em `/tmp` do container, é aceitável.
- **[Dois gateways rodando]**
  - Portas e projetos compose são distintos. O README mostra como parar o do spike sem apagar o volume.
- **[Três chaves por frente multiplicam o gerenciamento]**
  - As três são criadas e revogadas juntas, pelo `run_id`. A limpeza busca por `metadata.run_id`.

## Migration Plan

1. Subir o gateway da fábrica com `factory gateway init`, `factory gateway up` e `factory doctor`. O do spike pode continuar ou ser parado com `docker compose -p orcspike stop`.
2. Construir a imagem `orcfactory-agent:0.1`.
3. Abrir o servidor com `uv run --project factory langgraph dev`. No Studio, iniciar uma frente com o toy-repo.

Não há dados a migrar. Para reverter, basta parar o projeto `orcfactory` e não usar o `factory/`; o spike continua funcional.
