# Spec Delta

## MODIFIED Requirements

### Requirement: Lista de execuções
O painel SHALL listar as frentes e os Runs de fluxo com o título do item ou o nome do template e a versão, a situação (em andamento, aguardando decisão, encerrada com o estado final), a etapa atual, o gasto até o momento e quando começou. A lista MUST refletir uma mudança de situação sem recarregar a página.

#### Scenario: Frente passa a aguardar decisão
- **WHEN** uma frente em andamento chega à aprovação das specs com a lista aberta
- **THEN** a linha dela passa a mostrar "aguardando decisão" sem recarregar a página

#### Scenario: Frente encerrada
- **WHEN** uma frente termina em "abandonada"
- **THEN** a linha dela mostra esse estado final

#### Scenario: Run de fluxo na lista
- **WHEN** um Run de `network-recon` na versão 3 está no `forEach`
- **THEN** a linha dele mostra "network-recon v3", "em andamento" e a tarefa atual

### Requirement: Iniciar uma frente pelo painel
O painel SHALL permitir iniciar uma frente informando o item, o resumo de decisões e um repositório escolhido entre os cadastrados, e SHALL permitir iniciar um Run de um template por um formulário gerado a partir dos parâmetros declarados. Uma recusa do servidor MUST aparecer com o motivo.

#### Scenario: Início pelo painel
- **WHEN** o operador preenche o item, escolhe um repositório cadastrado e confirma
- **THEN** a frente aparece na lista como em andamento
- **AND** o painel abre a tela dessa execução

#### Scenario: Limite de frentes atingido
- **WHEN** o servidor recusa o início porque o limite de frentes ativas foi atingido
- **THEN** o painel mostra a contagem e o limite informados pelo servidor

#### Scenario: Formulário gerado de um template
- **WHEN** o operador escolhe `network-recon` para iniciar
- **THEN** o formulário mostra um campo obrigatório para `scope` e um campo de texto para `objective` já preenchido com o valor padrão
- **AND** ao informar o CIDR, o formulário mostra quantos endereços ele cobre

## ADDED Requirements

### Requirement: Catálogo de templates no painel
O painel SHALL listar os templates com nome, versão atual e última gravação, e mostrar um template numa versão escolhida, com o desenho das tarefas e o documento em YAML. Ele SHALL permitir importar ou colar um YAML para criar ou atualizar um template e exportar o YAML de uma versão. Os erros de validação MUST aparecer com o caminho do campo.

#### Scenario: Colar um template com erro
- **WHEN** o operador cola um template com uma dependência inexistente e grava
- **THEN** o painel mostra o erro com o caminho do campo, e o template não muda

#### Scenario: Ver uma versão antiga
- **WHEN** o operador escolhe a versão 2 de um template que está na versão 4
- **THEN** o painel mostra o desenho e o YAML da versão 2

### Requirement: Edição de agentes por formulário
O painel SHALL permitir criar e editar um agente por formulário, com o system prompt, o modelo, o orçamento, as permissões de ferramenta e o esquema de saída, e mostrar o histórico de versões com o autor de cada uma. O operador MUST NOT precisar escrever YAML para editar um agente.

#### Scenario: Ajuste do system prompt
- **WHEN** o operador altera o system prompt do `recon-scanner` no formulário e grava
- **THEN** o histórico mostra a versão nova com o nome do operador
