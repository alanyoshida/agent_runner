# Tasks

## 1. Estrutura do spike

- [ ] 1.1 Criar `.gitignore` na raiz ignorando `.env`, `spike/runs/` e caches do Python; verificar que `git check-ignore spike/runs/x .env` lista os dois caminhos (depois de `git init`, se o usuário optar por iniciar o repositório)
- [ ] 1.2 Criar o projeto Python em `spike/` com `uv` (pacote `orcspike`, dependências `httpx` e `pytest`) e verificar que `uv run --project spike pytest` executa sem erro de coleta
- [ ] 1.3 Criar `spike/.env.example` com as variáveis esperadas (chave do provedor, modelo, orçamento por execução, limites de tempo) e verificar que nenhuma delas tem valor real

## 2. Repositório-alvo de brinquedo

- [ ] 2.1 Criar `spike/fixtures/toy-repo/` com o CLI de tarefas (`add`, `list`) e seus testes; verificar que `pytest` passa dentro do diretório
- [ ] 2.2 Criar `spike/fixtures/item.md` com título e descrição do item (comando `done`) e implementar a leitura do item com recusa quando falta a descrição; verificar com teste unitário dos dois casos

## 3. Gateway LiteLLM

- [ ] 3.1 Criar `spike/docker/compose.yaml` com LiteLLM (imagem fixa por tag e digest) e Postgres em rede privada, lendo a chave real de `.env`; verificar que `docker compose up -d` deixa o LiteLLM respondendo no endpoint de saúde
- [ ] 3.2 Implementar criação de chave virtual com orçamento e metadado `run_id`, leitura do gasto e revogação; verificar com teste de integração que a chave criada funciona e que, depois de revogada, o gateway a recusa
- [ ] 3.3 Verificar o corte por orçamento criando uma chave com orçamento mínimo e confirmando a recusa após o limite; registrar o resultado como evidência de Q7

## 4. Sandbox do agente

- [ ] 4.1 Escrever `spike/docker/Dockerfile.agent` com OpenCode 1.19.5, OpenSpec 1.15.0, git, Python, `uv` e `pytest`; verificar que `docker run` da imagem mostra as duas versões esperadas
- [ ] 4.2 Escrever o `opencode.json` da imagem (provedor apontando para o LiteLLM, chave por variável de ambiente, permissões liberadas) e o script de entrada que prepara `/workspace` (cópia do repositório de brinquedo, `git init`, commit inicial, `openspec init --tools opencode`) antes de `opencode serve`; verificar que o workspace resultante tem um commit e que `openspec list --json` reporta uma raiz
- [ ] 4.3 Implementar o provisionamento: chave virtual, `docker run` com usuário sem root, `--cap-drop ALL`, `no-new-privileges`, limites de CPU e memória, etiqueta `orcspike.run`, porta livre publicada só em `127.0.0.1`, e espera de prontidão com prazo; verificar com teste de integração que o endereço devolvido responde e que a porta 4096 existente não é tocada
- [ ] 4.4 Implementar a falha de prontidão (erro com a saída recente do container e limpeza do que foi criado); verificar com teste que usa um comando de entrada inválido e confirma que não sobra container nem chave
- [ ] 4.5 Implementar a remoção (container removido, chave revogada, workspace preservado) e a limpeza de órfãos por etiqueta; verificar com teste de integração dos dois cenários da spec
- [ ] 4.6 Verificar o isolamento: inspecionar o ambiente e os arquivos do sandbox e confirmar que a chave real não aparece, que o processo não é root e que o servidor não aceita conexão por outro endereço da máquina; confirmar se o OpenCode aceita senha de servidor por variável de ambiente e ativá-la se aceitar
- [ ] 4.7 Verificar Q1: consultar `GET /command` em um sandbox e registrar se os comandos do OpenSpec aparecem; se não aparecerem, registrar o plano B (envio como prompt) em `spike/FINDINGS.md` e ajustar o driver para usá-lo

## 5. Driver de sessão

- [ ] 5.1 Gravar um fluxo real: criar uma sessão, enviar um prompt simples e salvar todos os eventos em `spike/tests/fixtures/events-sample.jsonl`; verificar que a gravação contém o evento de ociosidade da sessão e ao menos uma chamada de ferramenta
- [ ] 5.2 Implementar o envio de comando com checagem prévia em `GET /command` e o registro ordenado dos eventos em `events.jsonl`; verificar com teste que um comando inexistente falha sem enviar mensagem e que os eventos gravados preservam a ordem
- [ ] 5.3 Implementar a classificação do resultado (concluída, pergunta pendente, incompleta, erro, tempo esgotado) com a conferência recebida como função; verificar com testes unitários que reproduzem cada cenário da spec a partir de eventos gravados ou sintéticos
- [ ] 5.4 Implementar o relógio de execução ativa que para durante pergunta pendente e o abort ao estourar o limite; verificar com teste que uma espera longa por resposta não gera "tempo esgotado" e que o estouro em execução chama o abort
- [ ] 5.5 Implementar a resposta a perguntas nos modos interativo (terminal) e automático (instrução fixa), registrando pergunta e resposta; verificar com teste que a resposta chega à mesma sessão e que o modo automático não lê a entrada padrão
- [ ] 5.6 Implementar a retomada de etapa incompleta com limite configurável; verificar com teste os cenários "retomada resolve" e "retomadas esgotadas"
- [ ] 5.7 Documentar em `spike/README.md` os resultados possíveis de uma etapa e o formato de `events.jsonl`; verificar que os nomes no documento batem com os do código

## 6. Execução headless de uma change

- [ ] 6.1 Implementar as conferências por artefatos executadas no sandbox: propose (artefatos de planejamento presentes e change válida) e apply (tarefas marcadas e `pytest` passando); verificar com testes que usam workspaces preparados para os casos de sucesso e de falha de cada uma
- [ ] 6.2 Implementar a sequência propose e apply com o preâmbulo fixo do modo headless, iniciando apply somente após propose conferida; verificar com teste que usa um driver falso e confirma que apply não roda quando propose não conclui
- [ ] 6.3 Implementar o commit por etapa conferida em uma branch da execução; verificar que, após uma execução completa, a branch tem um commit de propose e um de apply
- [ ] 6.4 Implementar o relatório da execução (`report.md` e `report.json`: resultado, duração, perguntas, retomadas, tokens e custo por etapa, resultado final), gravado também em caso de falha, com remoção do sandbox em bloco `finally`; verificar com teste que força uma falha e confirma relatório gravado e sandbox removido
- [ ] 6.5 Implementar o comando de linha `orcspike run` (item, modo automático ou interativo, número de execuções) e o resumo de execuções repetidas; verificar que `orcspike run --help` descreve as opções e que um teste com execuções falsas produz o resumo com contagem e médias
- [ ] 6.6 Documentar em `spike/README.md` como subir o gateway, configurar `.env`, rodar uma execução e ler o relatório; verificar seguindo os passos do documento do zero

## 7. Execuções reais e achados

- [ ] 7.1 Rodar uma execução real no modo automático com o item do repositório de brinquedo e confirmar que o relatório é gerado; corrigir o que impedir a execução de chegar ao fim
- [ ] 7.2 Rodar três execuções do mesmo item e confirmar que o resumo é gerado com cada execução em sandbox e workspace próprios
- [ ] 7.3 Verificar Q6 a partir dos registros: chamadas de ferramenta e streaming funcionando pelo LiteLLM e presença ou ausência de leitura de cache de prompt nos dados de uso; se a rota compatível com OpenAI falhar, testar a rota de passagem nativa e registrar a comparação
- [ ] 7.4 Escrever `spike/FINDINGS.md` respondendo Q1 a Q8 do design, cada resposta com o caminho da evidência em `spike/runs/`, as limitações do experimento e as implicações para o v0; verificar que nenhuma pergunta ficou sem resposta ou sem evidência
- [ ] 7.5 Confirmar a limpeza final: nenhum container com a etiqueta `orcspike.run` e nenhuma chave virtual ativa após as execuções, e os servidores OpenCode que já existiam na porta 4096 continuam em execução

## Workflow follow-up

- Revisar `spike/FINDINGS.md` com o usuário e decidir se o desenho segue como está.
- Arquivar a change depois dessa revisão.
- Abrir a próxima change (v0: grafo LangGraph com uma frente) a partir dos achados.
