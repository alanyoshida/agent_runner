# Spec Delta

## MODIFIED Requirements

### Requirement: Pausa humana por interrupção
Toda decisão humana SHALL ser feita por uma interrupção do grafo. A interrupção MUST trazer o tipo da decisão, o contexto necessário para decidir e as respostas aceitas. A frente MUST ficar parada até receber uma resposta válida.

As respostas aceitas MUST vir também de forma estruturada: uma lista de ações, cada uma com identificador, rótulo e os campos que aceita. Cada campo traz nome, tipo, se é obrigatório e, quando couber, as opções. Essa lista MUST bastar para montar um formulário sem conhecer o tipo da decisão.

Uma resposta inválida MUST ser recusada, e a interrupção continua pendente.

#### Scenario: Interrupção pendente
- **WHEN** a frente chega a uma decisão humana
- **THEN** o estado da frente mostra a interrupção pendente, com tipo, contexto e respostas aceitas
- **AND** nenhum comando novo é enviado ao agente

#### Scenario: Resposta inválida
- **WHEN** a interrupção recebe uma resposta fora das aceitas
- **THEN** a resposta é recusada com o motivo
- **AND** a mesma interrupção volta a ficar pendente

#### Scenario: Ações da aprovação das specs
- **WHEN** a frente pede a aprovação das specs
- **THEN** a interrupção lista as ações "aprovar", "ajustar" e "rejeitar"
- **AND** a ação "ajustar" declara um campo de texto obrigatório para a orientação

#### Scenario: Campos de uma pergunta escalada
- **WHEN** a frente pede a resposta de duas perguntas escaladas
- **THEN** a interrupção declara um campo por pergunta, com as opções do agente
- **AND** cada campo indica se aceita texto livre

#### Scenario: Formato da resposta preservado
- **WHEN** a interrupção de aprovação recebe `{"decisao": "aprovar"}`
- **THEN** a resposta é aceita como antes

### Requirement: Falha de etapa vira decisão humana
Uma etapa do Dev pode terminar como "erro", "tempo esgotado" ou "incompleta" depois de esgotar as retomadas, ou como "interrompida" quando o operador a interrompe. Nesse caso, a frente SHALL pedir uma decisão humana por interrupção, com a causa e o resultado da etapa. As respostas aceitas são:
- **tentar de novo, com orientação opcional:** a mesma sessão continua a etapa.
- **abandonar:** a frente termina em "falha".

#### Scenario: Nova tentativa resolve
- **WHEN** o apply termina como "incompleta" e você responde "tentar de novo"
- **THEN** a mesma sessão recebe a instrução de continuar
- **AND** se a conferência passar, a frente segue para a revisão

#### Scenario: Orçamento esgotado
- **WHEN** a etapa termina em "erro" porque o orçamento da chave virtual acabou
- **THEN** a interrupção de falha informa que a causa é orçamento esgotado

#### Scenario: Etapa interrompida pelo operador
- **WHEN** o operador interrompe o apply em andamento
- **THEN** a sessão do agente é abortada e a etapa termina como "interrompida"
- **AND** a interrupção de falha informa a causa "interrompida pelo operador"
- **AND** o sandbox continua de pé

#### Scenario: Continuar depois de interromper
- **WHEN** a etapa foi interrompida e você responde "tentar de novo" com uma orientação
- **THEN** a mesma sessão recebe a orientação e continua a etapa

## ADDED Requirements

### Requirement: Interrupção de etapa pelo operador
Uma etapa do agente em andamento, do Dev ou do Revisor, SHALL poder ser interrompida a pedido do operador. A etapa MUST parar em poucos segundos, sem esperar o limite de tempo dela, e o tempo ativo, as ferramentas e os tokens contados até ali MUST ser preservados no histórico.

#### Scenario: Interrupção durante o propose
- **WHEN** o operador interrompe a etapa trinta segundos depois de o propose começar
- **THEN** a etapa termina como "interrompida" em poucos segundos
- **AND** o histórico registra a etapa com o tempo ativo e os tokens até a interrupção

#### Scenario: Interrupção durante a revisão
- **WHEN** o operador interrompe a etapa enquanto o Revisor trabalha
- **THEN** a frente pede a decisão de falha de etapa
- **AND** "tentar de novo" volta para a revisão

### Requirement: Autoria das decisões humanas
A frente SHALL registrar, em cada decisão humana, quem decidiu e quando. O relatório MUST mostrar o autor e o momento de cada decisão. Quando a frente é operada sem identidade, o autor MUST ser registrado como "local".

#### Scenario: Aprovação com autor
- **WHEN** a operadora `ana` aprova as specs
- **THEN** o histórico da frente registra a decisão com `ana` como autora e o momento
- **AND** o relatório final lista a aprovação com a autora

#### Scenario: Decisões de pessoas diferentes
- **WHEN** `ana` responde a uma pergunta escalada e `bruno` aprova as specs da mesma frente
- **THEN** o relatório atribui cada decisão à pessoa que a tomou

#### Scenario: Operação sem identidade
- **WHEN** a frente é conduzida pelo servidor de desenvolvimento local, sem login
- **THEN** cada decisão é registrada com o autor "local"
