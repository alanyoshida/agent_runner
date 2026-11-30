# Spec Delta

## Purpose

Define o formato declarado de um fluxo de agentes e dos agentes que ele usa, para que um time descreva o que o fluxo faz sem programar o grafo, e para que o servidor recuse um documento inválido antes de qualquer execução.

## ADDED Requirements

### Requirement: Documentos FlowTemplate e Agent
O sistema SHALL aceitar dois tipos de documento, identificados por `apiVersion: orcstrator/v1alpha1` e por `kind`: `FlowTemplate` e `Agent`. As chaves dos documentos MUST ser em inglês. Cada documento MUST ter `metadata.name` único dentro do seu tipo, em kebab-case. Um documento de outro `apiVersion` ou `kind` MUST ser recusado com o valor recebido.

#### Scenario: Documento reconhecido
- **WHEN** um `FlowTemplate` com `metadata.name: network-recon` é enviado
- **THEN** o documento é aceito como template de fluxo com esse nome

#### Scenario: Tipo desconhecido
- **WHEN** um documento com `kind: Workflow` é enviado
- **THEN** o documento é recusado com a mensagem de que `Workflow` não é um tipo aceito

#### Scenario: Nome fora do padrão
- **WHEN** um `Agent` com `metadata.name: Recon Scanner` é enviado
- **THEN** o documento é recusado com a indicação de que o nome precisa ser kebab-case

### Requirement: Definição de um agente
Um `Agent` SHALL declarar o system prompt, o modelo, o orçamento máximo por execução em dólares e as permissões de ferramenta. Ele MAY declarar um esquema de saída padrão. O modelo MUST ser um nome de modelo do gateway.

#### Scenario: Agente completo
- **WHEN** um `Agent` declara `systemPrompt`, `model: recon-scanner`, `budgetUsd: 1.00` e `tools` com `bash: allow`
- **THEN** o agente é aceito

#### Scenario: Orçamento ausente
- **WHEN** um `Agent` não declara `budgetUsd`
- **THEN** o documento é recusado com a indicação do campo que falta

### Requirement: Parâmetros tipados do template
Um `FlowTemplate` SHALL declarar os parâmetros que recebe em `spec.arguments.parameters`, cada um com nome, tipo, obrigatoriedade e valor padrão opcional. Os tipos aceitos são `string`, `number`, `boolean` e `cidr`. Um valor de tipo `cidr` MUST ser uma rede IPv4 em notação CIDR.

#### Scenario: Parâmetro com valor padrão
- **WHEN** o template declara `objective` do tipo `string` com valor padrão e um Run não informa esse argumento
- **THEN** o Run recebe o valor padrão

#### Scenario: CIDR inválido
- **WHEN** um Run informa `scope: 192.168.10.0/33`
- **THEN** o Run é recusado com a indicação de que o valor não é um CIDR válido

#### Scenario: Obrigatório ausente
- **WHEN** um Run não informa um parâmetro obrigatório sem valor padrão
- **THEN** o Run é recusado com o nome do parâmetro

### Requirement: Tarefas do fluxo em DAG
O `FlowTemplate` SHALL descrever o fluxo como um conjunto de tarefas, cada uma com nome único e a lista das tarefas de que depende. Cada tarefa é de um dos tipos `agent`, `gate`, `forEach`, `repeatUntil` ou `aggregate`. As dependências MUST formar um grafo sem ciclos, e uma dependência a uma tarefa inexistente MUST ser recusada.

#### Scenario: Dependências válidas
- **WHEN** a tarefa `approve-plan` depende de `plan`, e `plan` não depende de nada
- **THEN** o template é aceito com `plan` executada antes de `approve-plan`

#### Scenario: Ciclo entre tarefas
- **WHEN** `scan` depende de `aggregate`, e `aggregate` depende de `scan`
- **THEN** o template é recusado com as tarefas que formam o ciclo

#### Scenario: Dependência inexistente
- **WHEN** uma tarefa depende de `report`, que não existe no template
- **THEN** o template é recusado com o nome que não foi encontrado

### Requirement: Tarefa de agente
Uma tarefa `agent` SHALL referenciar um `Agent` cadastrado pelo nome, trazer o texto da tarefa e declarar o arquivo de saída. Ela MAY declarar um esquema que substitui o do agente. Uma referência a um agente que não existe MUST ser recusada ao salvar o template.

#### Scenario: Agente referenciado
- **WHEN** a tarefa `plan` referencia o agente `recon-planner`, cadastrado
- **THEN** o template é aceito

#### Scenario: Agente não cadastrado
- **WHEN** a tarefa `plan` referencia o agente `recon-planer`, que não existe
- **THEN** o template é recusado com o nome do agente não encontrado

### Requirement: Tarefas de controle
O template SHALL aceitar três tarefas de controle: um `gate`, com as ações aceitas e os campos de cada ação; um `forEach`, com os itens, o nome da variável do item e o paralelismo máximo; e um `repeatUntil`, com a condição de parada e o máximo de voltas. Um `repeatUntil` sem máximo de voltas MUST ser recusado.

#### Scenario: Portão com ações
- **WHEN** um `gate` declara as ações `approve`, `adjust` e `reject`, e `adjust` tem um campo de texto obrigatório
- **THEN** o template é aceito

#### Scenario: Repetição sem limite
- **WHEN** um `repeatUntil` não declara `maxIterations`
- **THEN** o template é recusado com a indicação de que o máximo de voltas é obrigatório

#### Scenario: Paralelismo inválido
- **WHEN** um `forEach` declara `parallelism: 0`
- **THEN** o template é recusado com a indicação de que o paralelismo precisa ser pelo menos 1

### Requirement: Tarefa de agregação
Uma tarefa `aggregate` SHALL receber as saídas de uma tarefa anterior, inclusive todas as saídas dos ramos de um `forEach`, e produzi-las consolidadas por meio de um agente, com o seu próprio arquivo de saída.

#### Scenario: Agregação dos ramos
- **WHEN** a tarefa `aggregate` declara `from` apontando para o `forEach` `scan`
- **THEN** o template é aceito, com `aggregate` dependendo de `scan`

### Requirement: Expressões de referência
Os textos e campos do template SHALL aceitar expressões entre chaves duplas, que referenciam os parâmetros do fluxo, as saídas de tarefas anteriores, a variável do item de um `forEach` e, dentro de um `repeatUntil`, o número da volta atual. Uma expressão que referencia uma tarefa da qual a tarefa atual não depende, direta ou indiretamente, MUST ser recusada ao salvar.

#### Scenario: Parâmetro no texto da tarefa
- **WHEN** o texto da tarefa `plan` contém a expressão do parâmetro `scope`
- **THEN** o template é aceito

#### Scenario: Volta atual no arquivo de saída
- **WHEN** uma tarefa dentro de um `repeatUntil` declara o arquivo de saída com a expressão da volta atual
- **THEN** o template é aceito, e cada volta grava num arquivo próprio

#### Scenario: Volta atual fora de um repeatUntil
- **WHEN** uma tarefa fora de qualquer `repeatUntil` usa a expressão da volta atual
- **THEN** o template é recusado com a expressão e o motivo

#### Scenario: Saída de tarefa não anterior
- **WHEN** a tarefa `plan` referencia a saída de `aggregate`, que depende de `plan`
- **THEN** o template é recusado com a expressão e o motivo

### Requirement: Imagem e escopo de rede do sandbox
O `FlowTemplate` SHALL declarar a imagem do sandbox e MAY declarar o escopo de rede como uma expressão que resulta num parâmetro de tipo `cidr`. Um escopo que aponta para um parâmetro de outro tipo MUST ser recusado.

#### Scenario: Escopo pelo parâmetro
- **WHEN** o template declara `spec.sandbox.egress` com a expressão do parâmetro `scope`, de tipo `cidr`
- **THEN** o template é aceito

#### Scenario: Escopo de tipo errado
- **WHEN** `spec.sandbox.egress` aponta para um parâmetro do tipo `string`
- **THEN** o template é recusado com o nome do parâmetro e o tipo esperado

### Requirement: Posições para o editor visual
O `FlowTemplate` SHALL aceitar, num campo próprio, a posição de cada tarefa no desenho. Esse campo MUST NOT alterar a execução, e uma posição de uma tarefa que não existe MUST ser ignorada.

#### Scenario: Mesmo fluxo com posições diferentes
- **WHEN** dois templates diferem só nas posições das tarefas
- **THEN** os dois produzem a mesma execução

### Requirement: Versões dos documentos
Cada gravação de um `FlowTemplate` ou de um `Agent` com conteúdo diferente do da versão anterior SHALL criar uma versão nova, numerada em sequência. As versões anteriores MUST continuar disponíveis para leitura. Gravar um conteúdo idêntico ao da versão atual MUST NOT criar versão.

#### Scenario: Edição de um agente
- **WHEN** o system prompt do `recon-scanner`, na versão 3, é editado e gravado
- **THEN** o agente passa à versão 4
- **AND** a versão 3 continua disponível para leitura

#### Scenario: Gravação sem mudança
- **WHEN** o mesmo conteúdo da versão atual é gravado de novo
- **THEN** a versão continua a mesma

### Requirement: Validação completa antes de gravar
O sistema SHALL validar o documento inteiro antes de gravá-lo e MUST devolver todos os erros encontrados de uma vez, cada um com o caminho do campo no documento. Um documento com erro MUST NOT ser gravado.

#### Scenario: Vários erros
- **WHEN** um template tem um ciclo e uma referência a um agente inexistente
- **THEN** a recusa lista os dois erros, cada um com o caminho do campo
- **AND** nenhuma versão é criada
