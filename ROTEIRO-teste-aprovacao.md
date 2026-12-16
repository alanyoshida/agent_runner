# Roteiro: frente com LLM real e fluxo de aprovação (interface local)

Ambiente montado neste worktree (`teste-local-fluxo-aprovacao-8d5e3c`), commit `ada6c9b`.

| Peça | Onde | Situação |
|---|---|---|
| Gateway LiteLLM (`orcfactory`) | `127.0.0.1:4410` | já estava de pé, vindo do checkout principal. Não foi recriado |
| Modelo | `deepseek/deepseek-v4.1-flash-1017` nos três papéis (`FACTORY_MODEL_MODE=role`) | `factory doctor` ok: preços conhecidos e imagem `orcfactory-agent:0.1` presente |
| `langgraph dev` | `http://127.0.0.1:2024` | aba de terminal **langgraph dev 2024** |
| Interface local | `http://127.0.0.1:8710` | aba de terminal **factory ui 8710** |
| `.env` e `.secrets.env` | `factory/` deste worktree | copiados do checkout principal (permissão 600, fora do git) |

Orçamento por frente: Dev US$ 3, Revisor US$ 1, Produto US$ 0,50. Tempo limite: propose 15 min, apply 30 min, revisão 15 min.

Repositórios-alvo prontos (cópias do toy-repo, com um commit cada). Para encurtar os comandos:

```bash
S=/tmp/claude-1000/-home-alanyoshida-ORCstrator-langgraph--claude-worktrees-teste-local-fluxo-aprovacao-8d5e3c/43c1c3e5-7ae1-4b3c-8849-b9094b9f5050/scratchpad
```

- `$S/alvo-aprovacao`: cenários 1 e 2
- `$S/alvo-pergunta`: cenário 3

Essa pasta pode ser limpa num reinício da máquina. Se sumir, recrie os alvos com `uv run --project factory factory toy-repo <caminho>`, a partir da raiz do worktree.

---

## Cenário 1: ajustar e depois aprovar as specs (caminho feliz)

Objetivo: ver a pausa `aprovacao_specs`, mandar um ajuste, ver o Dev refazer o propose, aprovar e chegar a `pronta para integrar`.

1. Abra `http://127.0.0.1:8710` e clique em **Nova frente**.
   - **Item de roadmap:** cole o conteúdo de `factory/fixtures/item.md` (comando `done <id>`).
   - **Resumo de decisões:** deixe vazio.
   - **Repositório-alvo:** `$S/alvo-aprovacao`, com o caminho completo.
2. **Esperado logo depois:** a visão da frente abre. No grafo, `validar_entrada` e `provisionar` ficam verdes e o Dev fica amarelo.
   - Num outro terminal, confira o sandbox: `docker ps --filter label=orcfactory.run`.
3. Acompanhe o propose (alguns minutos). Clique no nó do Dev para ver o chat ao vivo.
   - Se o Dev perguntar algo, o Agente de Produto responde sozinho, citando a fonte. Isso aparece no nó do Produto.
   - Se o Produto escalar uma pergunta, a frente para em `pergunta`. Responda como no cenário 3 e siga.
4. **Pausa `aprovacao_specs`.** O nó humano das specs fica vermelho e pulsando. Clique nele.
   - **Confira na aba Pausa:** o nome da change, a proposal, as specs e a pré-revisão do Produto, com as divergências se houver.
   - **Confira o tempo:** espere 1 ou 2 minutos antes de responder. O tempo em pausa não pode contar no limite da etapa, e o sandbox continua de pé (`docker ps`).
5. Escolha **Ajustar**, com uma orientação concreta, por exemplo:
   > Inclua um cenário para `done` sem argumento: o comando falha com mensagem de uso e não altera o arquivo.
   - **Esperado:** o Dev volta a ficar amarelo, na mesma sessão. O chat mostra a orientação chegando.
   - **Esperado depois:** um novo commit e uma nova pré-revisão. A frente volta a parar em `aprovacao_specs`, agora com o cenário pedido nas specs.
6. Escolha **Aprovar**.
   - **Esperado:** Dev apply (até 30 min), depois commit, correções triviais e o Revisor. O Revisor abre uma conversa por volta, e você vê no nó dele.
   - Se o Revisor devolver, o Dev corrige sozinho, até 3 voltas. Na 3ª devolução, a frente para em `revisao_esgotada`: escolha **Aceitar** para terminar o teste.
7. **Estado final esperado:** `pronta para integrar`, com o nó final azul.
   - Aba **Relatório:** as etapas, os commits e as duas decisões em `aprovacao_specs` (ajustar, aprovar), com autor `local` e horário; também o gasto por papel, que não pode passar dos orçamentos.
   - Aba **Diff:** a change OpenSpec nova e o código do `done`.
   - No alvo, a branch foi acrescentada e o `main` não foi mexido:
     ```bash
     git -C $S/alvo-aprovacao branch -a && git -C $S/alvo-aprovacao log --oneline main
     ```
   - O sandbox foi removido: `docker ps --filter label=orcfactory.run` volta vazio para essa frente.
   - Os arquivos estão em `factory/runs/<run-id>/`: `report.md`, `sessoes/dev.json`, `sessoes/revisor-1.json`, `final.json`.

## Cenário 2: reinício do servidor durante a pausa

Faça no meio do cenário 1, na **segunda** parada em `aprovacao_specs` (antes de aprovar), ou numa frente nova.

1. Com a frente parada em `aprovacao_specs`, vá à aba **langgraph dev 2024** e pressione Ctrl+C.
2. Confira que o sandbox continua de pé: `docker ps --filter label=orcfactory.run`.
3. Suba de novo, na mesma aba e na raiz do worktree:
   ```bash
   uv run --project factory langgraph dev --config factory/langgraph.json --no-browser --no-reload
   ```
4. Recarregue a interface.
   - **Esperado:** a frente continua em pausa, no mesmo nó e com o mesmo contexto.
   - Ao aprovar, ela segue no mesmo sandbox e na mesma sessão do Dev, sem reenviar o propose. No chat, não aparece um segundo envio do propose.

## Cenário 3: pergunta escalada para você e rejeição das specs

Objetivo: ver o Produto escalar uma pergunta que não está no item, responder pelo formulário e terminar rejeitando as specs (estado `abandonada`).

1. Abra **Nova frente**.
   - **Item:** cole `factory/fixtures/item-ambiguous.md` (prioridade nas tarefas, sem detalhes).
   - **Resumo de decisões:** deixe **vazio**, de propósito. Com o `factory/fixtures/resumo.md` o Produto responderia sozinho.
   - **Repositório:** `$S/alvo-pergunta`.
2. **Esperado:** o Dev pergunta (quantos níveis, valor padrão, como exibir…). O Produto não acha a resposta no item e escala, e a frente para em `pergunta`.
   - Esse comportamento depende do modelo. Se o Dev não perguntar nada e seguir direto para as specs, anote isso como achado e pule para o passo 4.
3. Clique no nó em pausa.
   - **Confira na aba Pausa:** as perguntas que o Produto já respondeu aparecem com a resposta e a fonte, e as que esperam você trazem o motivo da escalada.
   - Responda cada uma (opção ou texto livre), por exemplo: três níveis `alta`/`media`/`baixa`, padrão `media`, exibição `[alta]` antes do texto.
   - **Esperado:** o Dev continua com as suas respostas. No relatório, essas respostas aparecem com origem `humano`.
4. Na pausa `aprovacao_specs`, confira se as specs refletem o que você respondeu e escolha **Rejeitar**.
   - **Esperado:** estado final `abandonada`, causa "specs rejeitadas na aprovação". O sandbox é removido, as chaves são revogadas e nenhuma branch de entrega é criada no alvo.

## Cenário 4 (opcional): resposta inválida pela API

Mostra que uma resposta fora do formato é recusada, sem perder a pausa. Use uma frente parada em `aprovacao_specs`:

```bash
T=$(curl -s -X POST localhost:2024/threads/search -H 'content-type: application/json' -d '{"status":"interrupted"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)[0]["thread_id"])')
curl -s -X POST localhost:2024/threads/$T/runs/wait -H 'content-type: application/json' -d '{"assistant_id":"frente","command":{"resume":{"decisao":"ajustar"}}}' > /dev/null
curl -s localhost:2024/threads/$T/state | python3 -c 'import sys,json;[print(i["value"].get("tipo"), "|", i["value"].get("resposta_recusada")) for t in json.load(sys.stdin)["tasks"] for i in t["interrupts"]]'
```

**Esperado:** a mesma `aprovacao_specs` volta, com `resposta_recusada` explicando que `ajustar` exige `orientacao`. Na interface, o motivo aparece na aba Pausa.

---

## O que anotar em cada cenário

- [ ] A pausa mostrou contexto suficiente para decidir, sem abrir arquivos à parte?
- [ ] O formulário aceitou e recusou o que devia, e o que você preencheu ficou na tela ao ser recusado?
- [ ] O grafo e o chat refletiram o andamento sem precisar recarregar?
- [ ] Gasto final por papel, no relatório, e tempo total da frente.
- [ ] Algum travamento, etapa que caiu em `falha_etapa` ou retomada inesperada? Guarde o `run-id` e o `events.jsonl`.

## Encerrar

1. Pare os servidores: Ctrl+C nas abas **langgraph dev 2024** e **factory ui 8710**.
2. Remova os sandboxes e revogue as chaves de frentes encerradas (frentes em pausa não são tocadas):
   ```bash
   uv run --project factory factory cleanup
   ```
3. O gateway `orcfactory` continua de pé: ele é do checkout principal. Os alvos em `$S` e `factory/runs/` podem ser apagados quando quiser.
