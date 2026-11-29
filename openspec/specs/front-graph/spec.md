# front-graph Specification

## Purpose

Conduz uma frente de trabalho da fábrica: leva um item de roadmap de propose até uma branch pronta para integrar, com pausas para decisões humanas, revisão e retomada após reinício.

## Requirements

### Requirement: Entrada da frente
Uma frente SHALL começar com três entradas: um item de roadmap (identificador, título e descrição), o resumo de decisões do explore e o caminho de um repositório git local. A frente MUST recusar a entrada, antes de provisionar qualquer coisa, se o item não tiver título ou descrição, se o caminho não for um repositório git com pelo menos um commit ou se o repositório não tiver uma raiz do OpenSpec.

#### Scenario: Entrada válida
- **WHEN** uma frente é iniciada com item completo, resumo de decisões e um repositório git com OpenSpec
- **THEN** a frente provisiona um sandbox e inicia a etapa de propose

#### Scenario: Repositório sem OpenSpec
- **WHEN** o caminho informado é um repositório git sem raiz do OpenSpec
- **THEN** a frente termina em "falha" com uma mensagem que indica `openspec init`
- **AND** nenhum sandbox ou chave virtual é criado

#### Scenario: Resumo de decisões vazio
- **WHEN** a frente é iniciada sem resumo de decisões
- **THEN** a frente é aceita
- **AND** o Agente de Produto passa a usar somente o item como fonte

### Requirement: Repositório-alvo preservado
A frente SHALL trabalhar num clone do repositório-alvo, dentro da pasta da execução. Até a entrega da branch, a frente MUST NOT alterar o repositório original: nem a working tree, nem o índice, nem as branches.

#### Scenario: Repositório original durante a frente
- **WHEN** uma frente está em andamento ou em pausa
- **THEN** `git status` e a lista de branches do repositório original são os mesmos de antes do início

### Requirement: Sequência da frente
A frente SHALL executar, nesta ordem:
1. propose pelo Dev;
2. pré-revisão do Agente de Produto;
3. aprovação humana das specs;
4. apply pelo Dev;
5. revisão.

Cada etapa do Dev MUST ser dada como concluída somente quando a sua conferência por artefatos passar. Uma etapa MUST NOT começar antes de a anterior estar concluída.

#### Scenario: Frente sem pausas extras
- **WHEN** o Dev conclui o propose sem perguntas, você aprova as specs, o apply é concluído e o Revisor aprova na primeira volta
- **THEN** a frente termina em "pronta para integrar"
- **AND** o histórico registra cada etapa na ordem

#### Scenario: Apply não começa sem aprovação
- **WHEN** o propose está concluído e a aprovação das specs ainda não foi respondida
- **THEN** nenhum comando de apply é enviado ao agente

### Requirement: Commit por etapa conferida
A frente SHALL commitar no clone, numa branch `factory/<run-id>`, o resultado de cada etapa conferida. Isso vale para o propose, para cada ajuste das specs, para o apply, para cada correção trivial e para cada volta de correção. Cada commit MUST identificar a etapa na mensagem.

#### Scenario: Commits de uma frente com uma volta de correção
- **WHEN** uma frente passa por propose, apply e uma volta de correção
- **THEN** a branch `factory/<run-id>` tem um commit para cada uma dessas etapas, em ordem

### Requirement: Pausa humana por interrupção
Toda decisão humana SHALL ser feita por uma interrupção do grafo. A interrupção MUST trazer o tipo da decisão, o contexto necessário para decidir e as respostas aceitas. A frente MUST ficar parada até receber uma resposta válida.

Uma resposta inválida MUST ser recusada, e a interrupção continua pendente.

#### Scenario: Interrupção pendente
- **WHEN** a frente chega a uma decisão humana
- **THEN** o estado da frente mostra a interrupção pendente, com tipo, contexto e respostas aceitas
- **AND** nenhum comando novo é enviado ao agente

#### Scenario: Resposta inválida
- **WHEN** a interrupção recebe uma resposta fora das aceitas
- **THEN** a resposta é recusada com o motivo
- **AND** a mesma interrupção volta a ficar pendente

### Requirement: Respostas aceitas estruturadas
Toda interrupção SHALL trazer as respostas aceitas também de forma estruturada: uma lista de ações, cada uma com identificador, rótulo e os campos que aceita. Cada campo traz nome, tipo, se é obrigatório e, quando couber, as opções. Essa lista MUST bastar para montar um formulário sem conhecer o tipo da decisão.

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

### Requirement: Aprovação das specs
Depois da pré-revisão, a frente SHALL pedir a aprovação humana das specs. A interrupção mostra o nome da change, os artefatos de planejamento e o relatório do Agente de Produto. As respostas aceitas são:
- **aprovar:** segue para o apply.
- **ajustar, com orientação em texto:** a orientação vai para a mesma sessão do Dev. O resultado é conferido de novo, passa por nova pré-revisão e volta para aprovação.
- **rejeitar:** a frente termina em "abandonada".

#### Scenario: Ajuste das specs
- **WHEN** você responde "ajustar" com uma orientação
- **THEN** a orientação é entregue à mesma sessão do Dev
- **AND** depois da nova conferência e da nova pré-revisão, a aprovação é pedida de novo

#### Scenario: Specs rejeitadas
- **WHEN** você responde "rejeitar"
- **THEN** a frente termina em "abandonada" sem enviar o apply

### Requirement: Perguntas do agente durante uma etapa
Quando o Dev fizer uma pergunta estruturada, a frente SHALL encaminhá-la ao Agente de Produto. Se ele escalar alguma das perguntas, a frente MUST pedir a resposta humana dessas perguntas por interrupção. A resposta completa MUST ser entregue à mesma sessão, e a etapa continua de onde parou.

#### Scenario: Pergunta respondida pelo Agente de Produto
- **WHEN** o Dev faz uma pergunta cuja resposta está no item ou no resumo de decisões
- **THEN** a resposta do Agente de Produto é entregue à sessão sem interrupção humana
- **AND** a pergunta, a resposta e a fonte ficam registradas

#### Scenario: Pergunta escalada
- **WHEN** o Agente de Produto escala uma pergunta
- **THEN** a frente fica em pausa com uma interrupção do tipo "pergunta", que traz as opções do agente e o motivo da escalada
- **AND** a sua resposta é entregue à mesma sessão do Dev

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

### Requirement: Retomada após reinício
O estado da frente SHALL ser salvo em checkpoint a cada passo. Depois de um reinício do servidor do grafo, a frente MUST poder continuar a partir do último checkpoint, reconectando-se ao mesmo sandbox e à mesma sessão. Isso MUST acontecer sem reenviar um comando que já tenha sido enviado.

#### Scenario: Reinício durante uma pausa
- **WHEN** o servidor do grafo é reiniciado enquanto a frente aguarda uma resposta humana
- **THEN** a interrupção continua pendente depois do reinício
- **AND** responder a ela faz a etapa continuar no mesmo sandbox e na mesma sessão

#### Scenario: Reinício durante uma etapa do agente
- **WHEN** o servidor do grafo é reiniciado enquanto o Dev executa uma etapa
- **THEN** ao retomar, a frente volta a acompanhar a sessão em andamento
- **AND** o comando da etapa é enviado uma única vez no total

### Requirement: Acompanhamento da frente
Enquanto uma etapa do agente está em andamento, a frente SHALL publicar o progresso dela: chamadas de ferramenta, mensagens do agente e tokens. O estado da frente MUST mostrar a etapa atual, a volta de revisão, as perguntas feitas e respondidas, o gasto até o momento e o caminho da pasta da execução.

#### Scenario: Progresso visível
- **WHEN** o Dev executa uma ferramenta durante o apply
- **THEN** o progresso publicado inclui o nome da ferramenta e a etapa

### Requirement: Entrega e estados finais
Uma frente SHALL terminar em exatamente um estado final:
- **"pronta para integrar":** a branch `factory/<run-id>` é trazida para o repositório-alvo como branch nova, sem mexer na working tree nem nas outras branches.
- **"abandonada"** ou **"falha":** a branch fica só no clone.

Em todos os casos, o sandbox MUST ser removido e um relatório MUST ser gravado.

#### Scenario: Frente pronta para integrar
- **WHEN** a frente termina em "pronta para integrar"
- **THEN** o repositório-alvo tem a branch `factory/<run-id>` com os commits da frente
- **AND** a branch atual e a working tree do repositório-alvo não mudaram
- **AND** o sandbox foi removido e as chaves virtuais da frente foram revogadas

#### Scenario: Branch já existe no repositório-alvo
- **WHEN** o repositório-alvo já tem uma branch com o mesmo nome
- **THEN** a branch existente não é alterada
- **AND** o relatório informa que a branch ficou só no clone

#### Scenario: Relatório da frente
- **WHEN** a frente termina, em qualquer estado final
- **THEN** a pasta da execução contém um relatório com:
  - o estado final;
  - cada etapa, com resultado, duração ativa, commits e tokens;
  - as perguntas e respostas, com a origem (Agente de Produto ou humano);
  - as voltas de revisão;
  - o gasto por papel.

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

### Requirement: Sessões dos agentes identificáveis
O estado da frente SHALL identificar a sessão do agente de cada papel: a sessão do Dev e a sessão do Revisor de cada volta de revisão, inclusive das voltas refeitas depois de uma falha. Isso MUST permitir mostrar a conversa de qualquer agente da frente a qualquer momento.

#### Scenario: Três voltas de revisão
- **WHEN** a frente passa por três voltas de revisão
- **THEN** o estado da frente lista três sessões do Revisor, cada uma com o número da volta

### Requirement: Transcrição das sessões preservada
Antes de remover o sandbox no fim da frente, o sistema SHALL gravar na pasta da execução a transcrição completa de cada sessão de agente da frente: mensagens, partes de texto, chamadas de ferramenta e perguntas. A falha em gravar uma transcrição MUST ser registrada no relatório, e a frente continua encerrando.

#### Scenario: Frente pronta para integrar
- **WHEN** a frente termina em "pronta para integrar"
- **THEN** a pasta da execução contém a transcrição da sessão do Dev e de cada sessão do Revisor
- **AND** o sandbox é removido depois disso

#### Scenario: Sandbox perdido antes do fim
- **WHEN** a frente termina e o sandbox já não existe
- **THEN** o relatório registra que as transcrições não puderam ser gravadas
- **AND** a frente termina normalmente
