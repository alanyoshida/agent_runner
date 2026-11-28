# agent-session-driver Specification

## Purpose

Conduz uma sessão de agente OpenCode pela API HTTP: envia comandos, acompanha os eventos e diz, sem depender do texto do chat, como cada etapa terminou e se o agente espera uma resposta.

## Requirements

### Requirement: Envio de comando a uma sessão
O sistema SHALL criar uma sessão em um servidor OpenCode e enviar a ela um comando nomeado com seus argumentos. Se o comando não existir no servidor, o envio MUST falhar antes de iniciar qualquer execução do agente.

#### Scenario: Comando existente
- **WHEN** um comando disponível no servidor é enviado com argumentos
- **THEN** o agente inicia a execução desse comando na sessão
- **AND** o identificador da sessão é devolvido para uso nas etapas seguintes

#### Scenario: Comando inexistente
- **WHEN** um comando que o servidor não lista é enviado
- **THEN** o envio falha com um erro que nomeia o comando
- **AND** nenhuma mensagem é enviada ao agente

### Requirement: Registro dos eventos da sessão
O sistema SHALL registrar, em ordem, os eventos emitidos pela sessão durante uma etapa, em um registro pertencente à execução. O registro MUST permitir reconstruir as mensagens do agente, as chamadas de ferramenta e as perguntas feitas.

#### Scenario: Etapa registrada
- **WHEN** uma etapa termina
- **THEN** o registro da execução contém os eventos dessa etapa na ordem em que ocorreram
- **AND** cada chamada de ferramenta feita pelo agente aparece no registro

### Requirement: Classificação do resultado de uma etapa
O sistema SHALL classificar o fim de cada etapa em exatamente um resultado: concluída, pergunta pendente, incompleta, erro ou tempo esgotado. Uma etapa MUST ser classificada como concluída somente quando a sessão está ociosa e a conferência fornecida para a etapa é satisfeita.

#### Scenario: Etapa concluída
- **WHEN** a sessão fica ociosa e a conferência da etapa é satisfeita
- **THEN** o resultado é "concluída"

#### Scenario: Agente faz uma pergunta estruturada
- **WHEN** o agente emite um pedido de pergunta e aguarda resposta
- **THEN** o resultado é "pergunta pendente"
- **AND** o texto da pergunta e as opções oferecidas ficam disponíveis para quem conduz a etapa

#### Scenario: Agente para sem concluir
- **WHEN** a sessão fica ociosa, não há pergunta pendente e a conferência da etapa não é satisfeita
- **THEN** o resultado é "incompleta"
- **AND** a última mensagem do agente fica disponível para quem conduz a etapa

#### Scenario: Erro na sessão
- **WHEN** a sessão emite um evento de erro ou um pedido de permissão
- **THEN** o resultado é "erro" e a causa é registrada

#### Scenario: Tempo de execução ativa esgotado
- **WHEN** o tempo de execução ativa da etapa ultrapassa o limite configurado
- **THEN** a execução do agente é abortada
- **AND** o resultado é "tempo esgotado"

### Requirement: Tempo de espera por resposta não conta como execução
O limite de tempo de uma etapa SHALL contar somente o tempo em que o agente está executando. O tempo em que a etapa aguarda a resposta de uma pergunta MUST NOT ser descontado desse limite.

#### Scenario: Resposta demorada
- **WHEN** uma pergunta pendente é respondida depois de um intervalo maior que o limite de tempo da etapa
- **THEN** a etapa continua normalmente
- **AND** não é classificada como "tempo esgotado" por causa da espera

### Requirement: Resposta a perguntas do agente
O sistema SHALL entregar a resposta de uma pergunta pendente à mesma sessão que a fez, e a etapa MUST prosseguir a partir dela. O sistema SHALL oferecer um modo interativo, em que uma pessoa responde, e um modo automático, que responde com uma instrução fixa para o agente decidir e registrar a suposição.

#### Scenario: Resposta em modo interativo
- **WHEN** há uma pergunta pendente e o modo é interativo
- **THEN** a pergunta é apresentada à pessoa e a resposta dela é entregue à sessão
- **AND** o agente continua a etapa na mesma sessão

#### Scenario: Resposta em modo automático
- **WHEN** há uma pergunta pendente e o modo é automático
- **THEN** a instrução fixa é entregue como resposta sem intervenção humana
- **AND** a pergunta e a resposta ficam registradas na execução

### Requirement: Retomada de etapa incompleta
Quando uma etapa termina como incompleta, o sistema SHALL enviar à mesma sessão uma instrução para continuar, até um número máximo configurado de retomadas. Esgotadas as retomadas, o resultado final da etapa MUST ser "incompleta".

#### Scenario: Retomada resolve
- **WHEN** uma etapa incompleta recebe a instrução de continuar e a conferência passa a ser satisfeita
- **THEN** o resultado final é "concluída"
- **AND** o número de retomadas usadas fica registrado

#### Scenario: Retomadas esgotadas
- **WHEN** a etapa continua incompleta depois do número máximo de retomadas
- **THEN** o resultado final é "incompleta"
- **AND** nenhuma nova instrução é enviada

### Requirement: Etapa suspensa por pergunta e continuada depois
O driver SHALL permitir que uma etapa termine devolvendo a pergunta pendente, sem responder a ela. Depois, numa chamada separada, a etapa continua: a resposta é entregue à mesma sessão e o acompanhamento segue até o próximo resultado. As contagens da etapa MUST ser acumuladas entre as chamadas: tempo ativo, retomadas, chamadas de ferramenta, perguntas e tokens.

#### Scenario: Continuação depois de uma resposta externa
- **WHEN** uma etapa termina como "pergunta pendente" e, mais tarde, a resposta é entregue numa nova chamada
- **THEN** a sessão recebe a resposta
- **AND** a etapa termina com um resultado que soma as contagens das duas chamadas

#### Scenario: Pergunta já respondida
- **WHEN** a continuação é pedida para uma pergunta que a sessão não tem mais como pendente
- **THEN** a resposta não é enviada
- **AND** o driver volta a acompanhar a sessão normalmente

### Requirement: Reconexão a uma sessão em andamento
O driver SHALL acompanhar uma sessão já em andamento sem reenviar o comando da etapa. Ao se reconectar, ele MUST descobrir o estado atual da sessão consultando o servidor: ocupada, ociosa ou com pergunta pendente. Ele não pode depender de eventos que tenham sido emitidos enquanto estava desconectado.

#### Scenario: Reconexão com a sessão ocupada
- **WHEN** o driver se reconecta a uma sessão que ainda está executando
- **THEN** ele acompanha os eventos até o fim da etapa, sem enviar comando

#### Scenario: Reconexão depois que a sessão ficou ociosa
- **WHEN** o driver se reconecta a uma sessão que ficou ociosa durante a desconexão
- **THEN** ele roda a conferência da etapa e classifica o resultado sem esperar novos eventos

#### Scenario: Reconexão com pergunta pendente
- **WHEN** o driver se reconecta a uma sessão que tem uma pergunta pendente
- **THEN** a etapa termina como "pergunta pendente", com a mesma pergunta

### Requirement: Envio de comando sobrevive à desconexão
O envio do comando de uma etapa SHALL ser feito de forma que a execução do agente continue mesmo se o processo que enviou o comando terminar.

#### Scenario: Processo do orquestrador encerrado durante a etapa
- **WHEN** o processo que enviou o comando termina enquanto o agente executa
- **THEN** o agente continua a etapa no sandbox
- **AND** um driver reconectado vê o resultado dela
