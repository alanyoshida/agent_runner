# headless-change-run Specification

## Purpose

Leva um item de roadmap pelo ciclo do OpenSpec (propose e apply) com um agente OpenCode sem humano no terminal, confere cada etapa pelos artefatos produzidos e deixa um relatório que mostra se a execução foi confiável.

## Requirements

### Requirement: Execução a partir de um item de roadmap
O sistema SHALL iniciar uma execução a partir de um item de roadmap que contenha título e descrição. A execução MUST produzir no repositório-alvo uma change do OpenSpec correspondente a esse item.

#### Scenario: Item válido
- **WHEN** uma execução é iniciada com um item que tem título e descrição
- **THEN** uma change para esse item passa a existir no repositório-alvo

#### Scenario: Item sem descrição
- **WHEN** uma execução é iniciada com um item sem descrição
- **THEN** a execução é recusada antes de provisionar um sandbox
- **AND** o erro indica o campo ausente

### Requirement: Sequência propose e apply
A execução SHALL conduzir a etapa de propose e, em seguida, a etapa de apply da mesma change. A etapa de apply MUST começar somente depois que a etapa de propose for conferida como concluída.

#### Scenario: Propose concluída
- **WHEN** a etapa de propose é conferida como concluída
- **THEN** a etapa de apply é iniciada para a mesma change

#### Scenario: Propose não concluída
- **WHEN** a etapa de propose termina com resultado diferente de "concluída"
- **THEN** a etapa de apply não é iniciada
- **AND** a execução termina como falha na etapa de propose

### Requirement: Conferência da etapa de propose por artefatos
O sistema SHALL considerar a etapa de propose concluída somente quando o OpenSpec reportar que todos os artefatos de planejamento da change existem e a change passar na validação do OpenSpec. A mensagem final do agente MUST NOT ser usada como evidência de conclusão.

#### Scenario: Agente declara conclusão sem os artefatos
- **WHEN** o agente afirma ter terminado, mas o OpenSpec reporta um artefato de planejamento ausente
- **THEN** a etapa de propose não é considerada concluída

#### Scenario: Artefatos completos e válidos
- **WHEN** todos os artefatos de planejamento existem e a validação da change passa
- **THEN** a etapa de propose é considerada concluída

### Requirement: Conferência da etapa de apply por artefatos
O sistema SHALL considerar a etapa de apply concluída somente quando todas as tarefas da change estiverem marcadas como feitas e a suíte de testes do repositório-alvo passar.

#### Scenario: Tarefas feitas e testes passando
- **WHEN** todas as tarefas estão marcadas como feitas e a suíte de testes passa
- **THEN** a etapa de apply é considerada concluída

#### Scenario: Testes falhando
- **WHEN** todas as tarefas estão marcadas como feitas, mas a suíte de testes falha
- **THEN** a etapa de apply não é considerada concluída
- **AND** a saída dos testes fica registrada na execução

### Requirement: Commit a cada etapa conferida
Depois de cada etapa conferida como concluída, o sistema SHALL gravar o estado do diretório de trabalho em um commit, em uma branch própria da execução. O commit MUST identificar a etapa e a change.

#### Scenario: Commits das etapas
- **WHEN** uma execução conclui propose e apply
- **THEN** a branch da execução contém um commit para a etapa de propose e outro para a etapa de apply

### Requirement: Execução sem humano no terminal
No modo automático, uma execução SHALL ir do início ao fim sem entrada interativa. O sistema MUST encerrar a execução com um resultado final mesmo quando uma etapa falha, e MUST remover o sandbox ao final.

#### Scenario: Execução automática completa
- **WHEN** uma execução é iniciada no modo automático sem terminal interativo
- **THEN** ela termina com um resultado final sem aguardar entrada

#### Scenario: Falha no meio da execução
- **WHEN** uma etapa termina em erro
- **THEN** a execução termina com resultado de falha
- **AND** o sandbox é removido e sua chave virtual é revogada

### Requirement: Relatório da execução
Cada execução SHALL gravar um relatório com o resultado de cada etapa, a duração de cada etapa, a quantidade de perguntas e de retomadas, os tokens e o custo consumidos e o resultado final. O relatório MUST ser gravado também quando a execução falha.

#### Scenario: Relatório de execução bem-sucedida
- **WHEN** uma execução conclui as duas etapas
- **THEN** o relatório mostra as duas etapas como concluídas, com duração, perguntas, retomadas, tokens e custo

#### Scenario: Relatório de execução com falha
- **WHEN** uma execução falha em uma etapa
- **THEN** o relatório identifica a etapa, o resultado dela e a causa registrada

### Requirement: Resumo de execuções repetidas
O sistema SHALL executar o mesmo item um número configurado de vezes, cada vez em um sandbox novo, e gravar um resumo com a quantidade de execuções bem-sucedidas e as médias de duração, custo, perguntas e retomadas.

#### Scenario: Três execuções do mesmo item
- **WHEN** o item é executado três vezes
- **THEN** cada execução usa um sandbox e um diretório de trabalho próprios
- **AND** o resumo informa quantas das três foram bem-sucedidas e as médias medidas
