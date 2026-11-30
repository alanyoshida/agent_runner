# Proposal

## Why

Hoje o servidor e o painel só executam a frente da fábrica, cuja topologia está escrita em código no LangGraph. Um time que queira montar o próprio fluxo de agentes, como um reconhecimento de rede de Red Team, precisaria programar um grafo novo. Esta change separa o "o que fazer" do motor: o fluxo vira um documento declarado, versionado e gerenciado no portal, que o servidor compila e executa com as mesmas garantias da frente (conferência por artefato, orçamento, pausa humana, retomada após reinício). O modelo se inspira no Argo Workflows (template, parâmetros, execução), sem depender dele.

A change entrega também o primeiro fluxo declarado, um reconhecimento de rede contra a rede real do operador. Por isso o escopo de rede precisa ser imposto pelo sandbox já agora: a rede atual dos sandboxes não é isolada, e um agente com `nmap` alcançaria qualquer endereço que a máquina alcança.

## What Changes

- **Formato declarado de fluxos**, com chaves em inglês e inspirado no Argo:
  - `FlowTemplate`: parâmetros tipados, imagem do sandbox, escopo de rede e um `dag` de tarefas com dependências. As tarefas são de cinco tipos: `agent`, `gate`, `forEach`, `repeatUntil` e `aggregate`.
  - `Agent`: system prompt, modelo, orçamento, permissões de ferramenta e esquema de saída, reutilizável por vários fluxos.
  - O documento guarda as posições dos nós num campo à parte, que o motor ignora, para o canvas da change seguinte.
- **Motor de fluxos.** O servidor compila um `FlowTemplate` num grafo LangGraph e o executa:
  - Cada tarefa de agente só termina quando o arquivo de saída existe e passa no esquema declarado.
  - O `forEach` roda os ramos em paralelo, até o limite declarado, num único sandbox. A falha de um ramo não para os outros, e no fim vem uma decisão humana única (`retry-failed`, `continue-without` ou `abort`).
  - `repeatUntil` repete um bloco até a condição ou o máximo de voltas.
  - Retomada após reinício, interrupção de etapa e autoria das decisões valem para os fluxos como para a frente.
- **Versões.** Cada gravação de template e de agente gera uma versão nova. Um Run fixa a versão do template e congela as versões dos agentes vigentes quando começa, e o relatório registra essas versões.
- **Catálogo no portal.**
  - Os templates podem ser listados, vistos com o desenho do grafo, importados ou colados em YAML com validação, e exportados.
  - Os agentes são criados e editados por formulário.
  - O Run é iniciado por um formulário gerado a partir dos parâmetros declarados.
  - A edição visual (canvas) fica para a change seguinte.
- **Escopo de rede imposto pelo sandbox.**
  - O sandbox de um fluxo com escopo fica numa rede interna, cuja única saída é um container de saída controlada. Essa saída só deixa passar o gateway de LLM e o CIDR informado no Run.
  - A máquina da fábrica, o loopback e as redes do Docker ficam excluídos mesmo dentro do CIDR.
  - O portal mostra quantos endereços o CIDR cobre.
- **Sandbox genérico.**
  - O sandbox de um fluxo usa a imagem declarada no template e uma pasta de trabalho vazia, em vez do clone de repositório.
  - Cada agente do fluxo recebe uma chave virtual própria, com orçamento próprio.
- **Exemplo: reconhecimento de rede.** Template, agentes, esquemas de saída e uma imagem de sandbox com `nmap`:
  - um planejador propõe os alvos dentro do escopo, e um portão os aprova;
  - um `forEach` varre os alvos em paralelo, e um agregador consolida os achados;
  - um `repeatUntil` refaz as voltas que faltarem, e o relatório final sai em Markdown.
- A frente da fábrica continua em código e é servida ao lado dos fluxos declarados.
- **Fora desta change:**
  - agendamento (Schedule, agendador, pré-aprovação de portões), que vem na change `add-flow-schedules`;
  - o canvas de edição;
  - gatilhos por evento;
  - fila de sandboxes;
  - permissão por cliente.

## Capabilities

### New Capabilities
- `flow-definition`: o formato `FlowTemplate` e `Agent`, a validação dos documentos, os parâmetros tipados e as versões.
- `flow-execution`: a compilação de um template num grafo e a execução dele: tarefas de agente com saída conferida, portões, `forEach` em paralelo, `repeatUntil`, agregação, versões congeladas no Run e relatório.
- `flow-catalog`: guarda e API dos templates e agentes com versões, importação e exportação em YAML, e Runs iniciados a partir de um template com argumentos.
- `sandbox-network-scope`: a saída controlada que impõe o CIDR de um Run ao sandbox, com as exclusões automáticas.
- `network-recon-flow`: o fluxo de exemplo de reconhecimento de rede, com os seus agentes, esquemas, imagem e relatório.

### Modified Capabilities
- `run-server`: iniciar uma execução passa a valer para qualquer agente servido, inclusive os templates de fluxo, com a entrada validada contra os parâmetros declarados. A estrutura do grafo passa a trazer o tipo de cada tarefa do fluxo. O limite de execuções ativas passa a contar os Runs de fluxos.
- `operator-panel`: o início de uma execução e a lista de execuções passam a cobrir os fluxos. Entram as telas de catálogo de templates e de agentes.
- `agent-sandbox`: o provisionamento passa a aceitar a imagem e a pasta de trabalho vazia de um fluxo. A chave virtual passa a ser por agente do fluxo, e não só pelos papéis fixos da frente.

## Impact

- **Código novo** em `factory/src/factory/`:
  - um pacote de fluxos com o modelo dos documentos, a validação, o compilador para `StateGraph` e os nós genéricos;
  - a guarda dos templates e agentes no Postgres do servidor;
  - a saída controlada do sandbox;
  - o registro de agentes do servidor, que passa a carregar os templates ao lado da frente.
- **Servidor:** rotas novas para templates, agentes e versões, e o `run.start` aceitando a referência a um template.
- **Painel:** telas de catálogo, formulário de início gerado e lista de execuções com o template e a versão.
- **Sandbox e infraestrutura:**
  - uma imagem nova de sandbox com `nmap`;
  - um container de saída com `NET_ADMIN` e `nftables`, criado por Run;
  - uma rede interna por Run;
  - o sandbox do recon sem root e sem capacidades, como o da frente, com varredura por conexão (`-sT`).
- **Dependências:** uma biblioteca de validação por JSON Schema para as saídas dos agentes e um analisador de YAML.
- **Gateway:** os aliases de modelo dos agentes precisam existir no LiteLLM com preço conhecido.
- **Segurança:** o recon age sobre a rede real do operador. O CIDR é livre, por decisão do usuário, e quem o impõe é a saída controlada, não o prompt.
