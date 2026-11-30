# Tasks

## 1. Verificações que decidem o desenho

- [x] 1.1 Com um grafo mínimo de `Send` para 4 ramos, `max_concurrency=2` e `durability="sync"` sobre um Postgres descartável, encerrar o processo com 1 ramo concluído e 2 em andamento, e retomar noutro processo. Verificar que nunca houve mais de 2 ramos ao mesmo tempo, que o ramo concluído não voltou a rodar e que os outros terminaram. Registrar em `factory/NOTES.md`; se falhar, adotar o ramo como subgrafo (D5) e registrar.
- [x] 1.2 Num sandbox com OpenCode 1.19.5 e um `opencode.json` gerado com dois agentes, cada um com provider, system prompt e permissões próprios, enviar uma mensagem para cada agente. Verificar no histórico da sessão que cada mensagem usou o modelo e o system prompt do agente, e que uma ferramenta negada num agente é recusada sem pedido de permissão. Registrar em `NOTES.md` (D6).
- [x] 1.3 Montar à mão a topologia do D8: rede interna, dono do netns, saída com `nftables` e um sandbox com `NET_RAW` sem `NET_ADMIN`, com o CIDR de um container-alvo de teste. Verificar com um registro de cada tentativa:
  - `nmap -sS` e `-sT` alcançam o alvo;
  - um segundo container fora do CIDR, a máquina da fábrica e um endereço da internet ficam bloqueados;
  - `ip route replace` falha no sandbox;
  - um socket de pacote enviando para o bridge de saída não chega a destino nenhum.

  Registrar em `NOTES.md`; se o socket de pacote escapar, tirar o `NET_RAW` do desenho e registrar.
- [x] 1.4 Com `jsonschema` 2020-12, registrar o formato `x-in-scope` ligado a um CIDR e validar um plano com um alvo dentro e um fora. Verificar que o alvo fora é recusado com o caminho do campo. Registrar em `NOTES.md`.

## 2. Estrutura e dependências

- [x] 2.1 Acrescentar `pyyaml` e `jsonschema` ao `factory/pyproject.toml` e criar o pacote `factory/src/factory/flows/` com os módulos do D1. Verificar que `uv sync --project factory` instala e que os testes sem serviços externos passam como antes.

## 3. Formato e validação

- [x] 3.1 Implementar os modelos `FlowTemplate` e `Agent` com as tarefas como união discriminada, os parâmetros tipados (`string`, `number`, `boolean`, `cidr`) e o campo de posições. Verificar com testes os cenários das specs: documento reconhecido, tipo desconhecido, nome fora do padrão, agente sem orçamento, `repeatUntil` sem máximo, `parallelism: 0` e CIDR inválido.
- [x] 3.2 Implementar as expressões do D3, com resolução, renderização e a lista de dependências de cada expressão, e a condição booleana do `repeatUntil`. Verificar com testes a resolução de parâmetros, de saídas de tarefa e da variável do `forEach`, a recusa de caminho inexistente e a condição com `not`.
- [x] 3.3 Implementar as regras do grafo: nomes únicos, dependências existentes, ciclos, expressões que só apontam para tarefas anteriores, `egress` de tipo `cidr`, `rerun` só para tarefa anterior ao portão e agentes cadastrados. Os erros das duas camadas saem juntos, com o caminho do campo. Verificar com testes cada recusa e o cenário de dois erros recusados de uma vez.
- [x] 3.4 Gerar o JSON Schema dos dois documentos a partir dos modelos. Verificar com teste que o `network-recon` de exemplo passa nele e que um documento com tipo de tarefa desconhecido não passa.

## 4. Catálogo

- [x] 4.1 Criar `server/sql/002_catalogo.sql` com `flow_templates`, `flow_agents` e `run_bindings` (D9). Verificar com teste `postgres` que um banco da v1 sobe para o esquema novo e que rodar de novo não altera nada.
- [x] 4.2 Implementar a guarda com versões: gravação com hash, sem versão nova para conteúdo igual, autor, leitura da atual e de uma versão, listagem, e remoção com as recusas da spec. Verificar com testes `postgres` os cenários de versão nova, gravação sem mudança, versão antiga legível, agente referenciado e documento em uso por Run ativo.
- [x] 4.3 Expor as rotas do catálogo: listar, ler (atual ou versão), gravar YAML ou JSON, exportar YAML, remover e o JSON Schema, todas com a autenticação do servidor e o autor. Verificar com testes da API: importação válida cria a versão 1; importação inválida devolve a lista de erros; exportar e importar reproduz o conteúdo; sem sessão dá 401.
- [x] 4.4 Documentar no `factory/README.md` o formato, com um exemplo comentado de `FlowTemplate` e de `Agent` e as rotas do catálogo. Verificar que o exemplo do README passa na validação, num teste que o lê do arquivo.

## 5. Sandbox genérico e saída controlada

- [x] 5.1 Acrescentar o `Dockerfile.egress`, com a imagem da saída e do dono do netns, e um comando para construí-la. Verificar que a imagem é construída e que `nft --version` roda nela.
- [x] 5.2 Generalizar o provisionamento para os Runs de fluxo:
  - imagem do template e pasta de trabalho vazia na pasta da execução;
  - `opencode.json` gerado por Run (D6), fora do workspace;
  - uma chave virtual por agente, com o orçamento dele;
  - recusa de modelo sem preço antes de criar qualquer coisa.

  Verificar com testes `docker` e `litellm`: o sandbox de um fluxo de teste lista os dois agentes; cada agente tem chave própria; nenhuma chave aparece no arquivo gerado; a frente continua provisionando como antes.
- [x] 5.3 Implementar a saída controlada do D8: rede interna, dono do netns, saída com as regras do CIDR sem as exclusões, e regras só do LiteLLM quando não há escopo. Gravar `egress.json`. Verificar com testes `docker` os cenários da spec `sandbox-network-scope`: endereço dentro, endereço fora, internet, máquina da fábrica, gateway de LLM, tentativa de trocar a rota e fluxo sem escopo.
- [x] 5.4 Fazer o `attach` recriar a saída a partir de `egress.json` e a remoção e a limpeza derrubarem a saída, o dono e a rede. Verificar com testes `docker`: saída removida à mão é recriada com o mesmo CIDR; falha na recriação vira erro com a causa; depois do fim do Run não sobra nenhum desses recursos.
- [x] 5.5 Expor a contagem de endereços e as exclusões de um CIDR. Verificar com teste que `192.168.0.0/16` dá 65.536 endereços e que as exclusões trazem os endereços da máquina.

## 6. Motor de fluxos

- [x] 6.1 Implementar a compilação do D4, com cache por `(nome, versão)`, o estado genérico e os nós `provisionar` e `encerrar`. Verificar com testes, usando dependências falsas, que um template de duas tarefas em sequência executa na ordem e termina em "concluída".
- [x] 6.2 Implementar a tarefa `agent` em `preparar`, `enviar` e `acompanhar`, com o texto resolvido, a chave de envio, a conferência da saída por esquema e `x-in-scope`, a retomada com o erro de validação e a falha de tarefa com `retry` e `abort`. Verificar com testes os cenários de saída válida, saída fora do esquema, nova tentativa e abortar.
- [x] 6.3 Implementar o `gate` com os efeitos `continue`, `rerun` e `reject`, o contexto declarado e a autoria no `historico`. Verificar com testes os cenários de aprovação, ajuste com nova passagem pelo portão e rejeição com remoção do sandbox.
- [x] 6.4 Implementar o `forEach` do D5: distribuição por `Send`, ramo num nó só com o arquivo do ramo, semáforo de paralelismo no ramo e junção com a decisão única de ramos. Verificar com testes, com dependências falsas, os cenários de paralelismo respeitado, lista vazia, um alvo fora do ar, `continue-without` e `retry-failed`.
- [x] 6.5 Implementar o `repeatUntil` e o `aggregate`. Verificar com testes os cenários de condição satisfeita na 2ª volta, máximo atingido registrado no relatório e agregação das saídas dos ramos concluídos.
- [x] 6.6 Ligar a parada de etapa a todos os ramos ativos e garantir a retomada. Verificar com testes:
  - interromper com 3 ramos ativos para os 3 e pede a decisão;
  - um processo novo sobre o mesmo checkpointer continua 2 ramos em andamento sem reenviar texto;
  - os ramos concluídos não voltam a rodar.
- [x] 6.7 Implementar o relatório do Run e os estados finais, com template, versões, argumentos, tarefas, decisões com autor, gasto por agente, ramos deixados de fora e o corpo vindo da última tarefa. Verificar com testes o cenário "Run concluído" e que em "abortada" as saídas continuam na pasta da execução.

## 7. Servidor

- [x] 7.1 Trocar o `dict` fixo de agentes por um provedor que resolve `frente` em código e os templates pelo catálogo, e fazer o `Executor` buscar o grafo pela versão gravada na thread, inclusive na retomada ao subir. Verificar com testes `postgres`: um template gravado aparece na lista de agentes sem reiniciar; um Run em pausa retoma com a versão dele depois que o template ganhou uma versão nova.
- [x] 7.2 Aceitar `run.start` para um template, com validação dos argumentos antes de qualquer efeito, criação do `run_binding` com as versões congeladas e o resumo para as listas (template, versão, tarefa atual, gasto). Verificar com testes da API os cenários de início de template, entrada fora dos parâmetros e agente editado durante um Run.
- [x] 7.3 Devolver a estrutura de um template por versão, com o tipo de cada tarefa, e contar os Runs de fluxo no limite de execuções ativas. Verificar com testes da API os cenários "Estrutura de um template" e "Frente e Run de fluxo somados", e que os testes da frente continuam passando.

## 8. Painel

- [x] 8.1 Gerar o formulário de início a partir dos parâmetros, mantendo o da frente, com a contagem de endereços e as exclusões no campo `cidr`. Verificar com testes do painel o cenário "Formulário gerado de um template" e que o início da frente continua igual.
- [x] 8.2 Mostrar o template e a versão na lista de execuções e a contagem de ramos no nó do `forEach` no desenho de um Run. Verificar com testes do painel o cenário "Run de fluxo na lista" e o "3 de 4 concluídos" no nó.
- [x] 8.3 Criar as telas de templates: lista, detalhe com desenho e YAML por versão, colar ou importar com os erros pelo caminho do campo, e exportar. Verificar com testes do painel os cenários "Colar um template com erro" e "Ver uma versão antiga".
- [x] 8.4 Criar a tela de agentes, com formulário e histórico de versões com autor. Verificar com testes do painel o cenário "Ajuste do system prompt" e que nenhum campo exige YAML.
- [x] 8.5 Documentar as telas novas na seção do painel do `factory/README.md`. Verificar que `npm test` e `npm run build` em `factory/panel` passam e que a varredura de recursos de terceiros da v1 continua limpa.

## 9. Fluxo de reconhecimento de rede

- [x] 9.1 Escrever em `factory/flows/builtin/` o `network-recon`, os agentes `recon-planner` e `recon-scanner`, os esquemas e os prompts:
  - plano com `x-in-scope`;
  - um arquivo de achados por alvo, com a evidência;
  - consolidado com `complete`;
  - system prompts que proíbem autenticação e exploração e fixam um ritmo conservador.

  Verificar com testes que os documentos passam na validação e que um plano com alvo fora do escopo é recusado.
- [x] 9.2 Acrescentar o `Dockerfile.recon`, sobre a imagem do agente, com `nmap` e `dnsutils` e sem ferramentas de exploração ou força bruta. Acrescentar também os aliases `recon-planner` e `recon-scanner` ao `litellm.config.yaml`, com preço. Verificar que a imagem é construída, que `nmap --version` roda nela e que o `litellm.config.yaml` montado no gateway declara os dois aliases com preço (o `docker compose config` não mostra o conteúdo desse arquivo).
- [x] 9.3 Fazer o `factory serve init` cadastrar o fluxo de exemplo sem sobrescrever versões editadas. Verificar com testes `postgres` os cenários "Primeira preparação" e "Template já editado".
- [x] 9.4 Documentar no `factory/README.md` como rodar o recon: construir as imagens, aplicar os aliases no gateway, iniciar pelo painel com um CIDR e o que a saída controlada bloqueia. Verificar seguindo o texto num Run com o `mock-model`. O modelo falso não grava saída, então o Run para na decisão de falha do `plan`, e `abort` o encerra. Isso confere o cadastro do exemplo, o início pela API, o sandbox, a saída e a limpeza. A chegada ao portão fica na 10.1, com modelo real.

## 10. Verificação integrada

- [x] 10.1 Com o modelo real (o `mock-model` não grava saída e não passa do `plan`), conduzir pelo servidor um Run do `network-recon` contra containers-alvo numa rede de laboratório (`FACTORY_FLOW_LAB_NETWORKS`), e conferir as telas no painel: aprovar o plano, ver os ramos em paralelo, interromper um ramo e escolher `continue-without`, e chegar a "concluída" com o relatório. Verificar o relatório, as versões registradas e que não sobra container, rede nem chave do Run. Registrar em `NOTES.md`.
- [ ] 10.2 Com o modelo real, rodar o `network-recon` contra um CIDR pequeno da rede do usuário, escolhido e aprovado por ele na hora. Verificar que só endereços do CIDR foram contatados, pelos registros da saída controlada, que o relatório lista hosts e serviços com evidência e que o gasto ficou dentro dos orçamentos. Registrar em `NOTES.md`.
- [x] 10.3 Conferir cada cenário das specs desta change contra os testes que o verificam, numa leitura independente. Registrar em `NOTES.md` a tabela por capacidade e o que depende de ambiente. Verificar que `openspec validate add-declarative-flows --strict` passa.

## Workflow follow-up

- Arquivar a change depois da revisão e sincronizar as specs.
- Planejar a change `add-flow-schedules` (Schedule, agendador, pré-aprovação de portões), sobre o catálogo e o motor desta.
