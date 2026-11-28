# Tasks

## 1. Verificações que decidem o desenho

- [x] 1.1 Num servidor OpenCode 1.19.5 descartável, enviar um `prompt_async` com `messageID` gerado no cliente, no formato crescente do OpenCode. Verificar que a mensagem aparece em `GET /session/{id}/message` com esse ID e na ordem certa, e que um segundo envio com o mesmo ID é detectável antes de ser feito. Registrar o resultado em `factory/NOTES.md` (D3).
- [x] 1.2 Comparar o propose disparado por `prompt_async`, com o template de `GET /command` expandido, com o mesmo propose por `/command`, usando o `mock-model`. Verificar que as mesmas instruções chegam ao agente e registrar em `NOTES.md`. Se forem diferentes, adotar o plano B do D3 e anotar.
- [x] 1.3 Encerrar o cliente no meio de um `/command` e de um `prompt_async`. Verificar em `GET /session/status` se a execução continua e registrar em `NOTES.md`.
- [x] 1.4 Verificar que `prompt_async` com `tools` desligando `edit`, `write` e `patch` impede o agente de usar essas ferramentas. Verificar também que `model` com outro provedor troca a chave usada, conferindo o gasto por chave no LiteLLM com o `mock-model`. Registrar em `NOTES.md`.
- [x] 1.5 Subir `langgraph dev` com um grafo mínimo de uma interrupção. Verificar e registrar em `NOTES.md`:
  - se o Studio exige login;
  - que nenhum trace sai com `LANGSMITH_TRACING=false`;
  - que a interrupção sobrevive a um reinício do servidor;
  - qual é o limite de tempo de job em segundo plano e como configurá-lo.

  Se o login for obrigatório, parar e decidir o plano B com o usuário.

## 2. Estrutura do pacote `factory/`

- [x] 2.1 Criar `factory/` com `pyproject.toml` (pacote `factory`, Python 3.14, `langgraph` 1.2.x, `langgraph-cli[inmem]` 0.4.x, `httpx`; dev: `pytest`), `langgraph.json` (grafo `frente`, `env` sem segredos) e `.env.example`. Acrescentar `factory/.env`, `factory/.secrets.env`, `factory/runs/` e `factory/.langgraph_api/` ao `.gitignore`. Verificar que `uv sync --project factory` instala, que `uv run --project factory pytest` coleta sem erro e que `git check-ignore` lista os quatro caminhos.
- [x] 2.2 Copiar `fixtures/toy-repo` do spike, já com OpenSpec inicializado, e criar `fixtures/item.md`, `fixtures/item-ambiguous.md` e `fixtures/resumo.md`. Verificar que o `pytest` do toy-repo passa e que `openspec list --json` nele reporta uma raiz.

## 3. Gateway da fábrica

- [x] 3.1 Criar `factory/docker/compose.yaml` (projeto `orcfactory`, porta `127.0.0.1:4410`, mesmas imagens com digest do spike) e `litellm.config.yaml` com os aliases `factory-dev`, `factory-review`, `factory-product` e `mock-model`. Cada alias tem preço por variável e, sem variável própria do papel, aponta para o modelo padrão. Verificar com `docker compose config` que os quatro aliases são resolvidos.
- [x] 3.2 Implementar `factory gateway init`, que gera o `.secrets.env` com permissão 600 só se ele não existir, e `factory gateway up`, que chama o compose com os dois `--env-file`. Verificar com testes unitários: primeira execução cria; segunda não muda os valores; recriar o `.env` não afeta os segredos.
- [x] 3.3 Implementar `gateway.py` (adaptado do spike): chaves com `metadata.run_id` e `metadata.role`, gasto por chave, revogação por `run_id` e leitura de preço por alias em `/model/info`. Verificar com teste de integração que um alias sem preço é detectado e que as chaves de um `run_id` são listadas e revogadas juntas.
- [x] 3.4 Implementar `factory doctor`, que confere a saúde do gateway, o preço de cada alias e a existência da imagem do agente. Verificar que ele aponta o alias sem preço e indica as variáveis a preencher. Documentar a preparação no `factory/README.md`.

## 4. Sandbox

- [x] 4.1 Adaptar `Dockerfile.agent`, `opencode.json` (provedores `litellm-dev` e `litellm-review`, cada um com sua chave por variável) e `entrypoint.sh`. O entrypoint não copia seed; gera os comandos `opsx-*`, se faltarem, e os põe em `.git/info/exclude`. Construir `orcfactory-agent:0.1` e verificar que, num clone do toy-repo, `GET /command` lista `opsx-propose` e que `git status` fica limpo.
- [x] 4.2 Implementar em `sandbox.py`:
  - provisionamento a partir de um clone `--no-hardlinks` do alvo em `runs/<run_id>/workspace`, na branch `factory/<run_id>`;
  - três chaves por papel;
  - verificação de preço antes do `docker run`;
  - `sandbox.json` com permissão 600.

  Verificar com testes de integração (`mock-model`): o repositório original fica intacto; com um alias sem preço, falha sem container e sem chave ativa; a chave do provedor não aparece no container.
- [x] 4.3 Implementar `attach(run_id)`, que reencontra container, porta e credenciais pelo `sandbox.json`, e informa sandbox perdido quando o container não existe. Verificar com teste de integração que um novo processo reconecta e que o servidor responde.
- [x] 4.4 Implementar a limpeza baseada em `final.json` e na existência da pasta da execução. Verificar com teste de integração que um sandbox de execução sem `final.json` é preservado e que um com `final.json` é removido, com as chaves revogadas.

## 5. Driver de sessão

- [x] 5.1 Adaptar `session.py`, com envio por `prompt_async` e `messageID` (conforme 1.1–1.3) e verificação de mensagem já enviada antes de enviar. Verificar com testes unitários (API falsa) que um envio repetido com o mesmo `messageID` não chega ao servidor.
- [x] 5.2 Implementar a reconexão: assinar o SSE e só depois consultar `GET /session/status` e `GET /question`. O driver classifica sessão ocupada, ociosa ou com pergunta pendente sem reenviar o comando. Verificar com testes unitários dos três cenários da spec e com um teste de evento emitido entre a consulta e a assinatura.
- [x] 5.3 Implementar a continuação de etapa depois de uma resposta externa. As contagens são acumuladas a partir de um registro passado na chamada, e o driver não responde a pergunta que já não está pendente. Verificar com testes unitários que as contagens somam as duas chamadas e que a pergunta já respondida não é reenviada.
- [x] 5.4 Verificar com teste de integração (`mock-model`) que um driver encerrado no meio de uma etapa e reconectado num processo novo vê o fim dela.

## 6. Conferências, git e entrega

- [x] 6.1 Adaptar `checks.py` (propose e apply do spike). Verificar com os testes unitários adaptados do spike.
- [x] 6.2 Implementar `gitops.py`, que faz o commit por etapa com a etapa na mensagem e não commita sem alteração. Verificar com testes unitários num repositório temporário.
- [x] 6.3 Implementar a entrega (`git fetch <clone> factory/<run_id>:factory/<run_id>` no alvo, recusando branch existente). Verificar com testes unitários que a branch chega com os commits, que a branch atual e a working tree do alvo não mudam e que uma branch existente não é alterada.

## 7. Agente de Produto

- [x] 7.1 Implementar a resposta a perguntas em `product.py`, com chamada ao alias `factory-product`, JSON validado, uma nova tentativa e escalada se falhar de novo. Verificar com testes unitários usando respostas de modelo gravadas: resposta válida, formato inválido duas vezes e orçamento esgotado.
- [x] 7.2 Implementar a conferência de citação (normalização de espaços e caixa, substring do item ou do resumo). Verificar com testes unitários: citação existente é aceita, citação inventada vira escalada e o resumo vazio usa só o item.
- [x] 7.3 Implementar a pré-revisão, que lê os artefatos da change no workspace e devolve veredito, divergências com os tipos da spec ou "indisponível" com a causa. Verificar com testes unitários usando respostas gravadas para uma change alinhada, uma com requisito fora do escopo e uma falha do modelo.
- [x] 7.4 Rodar a pré-revisão e as respostas com o modelo real, uma vez, sobre `item-ambiguous.md` e uma change de exemplo. Registrar em `NOTES.md` o custo e se as divergências esperadas apareceram.

## 8. Revisor

- [x] 8.1 Implementar as correções triviais: ler `.factory.toml` do alvo, executar os comandos no sandbox, refazer a conferência do apply e commitar ou descartar. Verificar com testes unitários: sem configuração, a etapa é pulada; com formatador, há commit; correção que quebra os testes é descartada.
- [x] 8.2 Implementar a revisão em `review.py`:
  - sessão nova por volta, com o provedor `litellm-review` e as ferramentas de edição desligadas;
  - prompt contra specs, design e tarefas;
  - veredito JSON extraído da última mensagem e validado;
  - descarte de alterações versionadas.

  Verificar com testes unitários: veredito válido, "devolvida" sem achado bloqueante é rejeitada, veredito ausente leva a nova tentativa, e uma alteração deixada pelo Revisor é descartada com aviso.

## 9. Grafo da frente

- [x] 9.1 Definir em `graph/state.py` o estado com o schema de entrada que o Studio mostra (item, resumo e repositório) e o estado interno: etapa, `messageID`, contagens, voltas, perguntas, divergências, histórico e gasto. Verificar que o grafo compila e que o schema de entrada tem os três campos.
- [x] 9.2 Implementar `validar_entrada`, `provisionar` e `encerrar` (remoção, gasto por papel, `report.md`, `report.json` e `final.json`). Verificar com testes unitários e fakes: entrada inválida termina em "falha" sem provisionar; o repositório sem OpenSpec indica `openspec init`; o relatório é gravado em todo estado final.
- [x] 9.3 Implementar `dev_preparar`, `dev_enviar`, `dev_acompanhar` e `commit`, com o preâmbulo do D5, a escolha da conferência pela etapa e o progresso por `get_stream_writer()`. Verificar com testes unitários: propose concluído segue para a pré-revisão; reexecutar `dev_enviar` não duplica o envio; o progresso publica o nome da ferramenta.
- [x] 9.4 Implementar `produto_responder`, `humano_pergunta` e `dev_responder`. Verificar com testes unitários (`InMemorySaver` e `Command(resume=...)`): pergunta respondida pelo Produto segue sem interrupção; lote misto gera uma interrupção com as três perguntas; resposta inválida mantém a interrupção.
- [x] 9.5 Implementar `produto_prerevisao` e `humano_specs`. Verificar com testes unitários:
  - "aprovar" envia o apply;
  - "ajustar" volta ao Dev, passa por nova conferência e nova pré-revisão e pede aprovação de novo;
  - "rejeitar" termina em "abandonada";
  - sem resposta, nenhum apply é enviado.
- [x] 9.6 Implementar `trivial`, `revisor_*`, `veredito` e `humano_revisao`. Verificar com testes unitários:
  - aprovação na segunda volta;
  - três devoluções levam a "revisão esgotada" sem quarta revisão;
  - as respostas "aceitar", "mais uma volta" e "abandonar".
- [x] 9.7 Implementar `humano_falha` e `entregar`. Verificar com testes unitários: "tentar de novo" continua a mesma sessão; orçamento esgotado aparece como causa; "abandonar" termina em "falha"; "pronta para integrar" entrega a branch.
- [x] 9.8 Verificar com teste unitário que um grafo novo, compilado sobre o mesmo checkpointer, continua uma frente em pausa, e que o comando da etapa foi enviado uma única vez no total.

## 10. Integração e documentação

- [x] 10.1 Rodar a frente pelo `langgraph dev` com o `mock-model` e fakes só para o Produto e o Revisor. Verificar que a frente provisiona, envia, reconecta depois de um reinício do servidor e termina com o sandbox removido e o relatório gravado.
- [x] 10.2 Rodar pelo Studio uma frente real com o toy-repo e `item-ambiguous.md`, respondendo pelo menos uma pergunta escalada e aprovando as specs. Verificar que ela termina em "pronta para integrar", com a branch no alvo, e registrar em `NOTES.md` o custo por papel, o tempo, as perguntas e as voltas.
- [x] 10.3 Completar o `factory/README.md` (preparar, rodar pelo Studio, cada tipo de interrupção com exemplo de resposta, relatório, limpeza e como parar o gateway do spike) e verificar que os comandos documentados rodam como escritos.

## Workflow follow-up

- Arquivar a change depois da revisão, sincronizando as specs `front-graph`, `product-agent`, `change-review`, `gateway-setup`, `agent-sandbox` e `agent-session-driver`.
