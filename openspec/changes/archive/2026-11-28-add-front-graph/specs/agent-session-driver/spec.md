# Spec Delta

## ADDED Requirements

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
