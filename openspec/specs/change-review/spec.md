# change-review Specification

## Purpose

Revisa a implementação de uma change antes de ela ser dada como pronta para integrar. Corrige sozinho apenas o que é trivial e determinístico; o resto devolve ao Dev, com limite de voltas e escalada para o humano.

## Requirements

### Requirement: Correções triviais determinísticas
Antes de cada revisão, o sistema SHALL executar os comandos de correção trivial configurados no repositório-alvo, como um formatador. Depois deles, a conferência do apply é refeita, e as mudanças que eles produzirem são commitadas como etapa própria.

Se não houver comandos configurados, a etapa MUST ser pulada.

Se a conferência do apply falhar depois das correções, essas mudanças MUST ser descartadas e registradas.

#### Scenario: Formatador configurado
- **WHEN** o repositório-alvo configura um comando de formatação e ele altera arquivos
- **THEN** a conferência do apply é refeita
- **AND** as alterações são commitadas antes da revisão

#### Scenario: Correção trivial quebra os testes
- **WHEN** a conferência do apply falha depois dos comandos de correção trivial
- **THEN** as alterações desses comandos são descartadas
- **AND** a revisão segue sobre o último commit conferido, com o ocorrido registrado

### Requirement: Revisão sem edição
O Revisor SHALL trabalhar numa sessão própria, separada da sessão do Dev. Ele tem acesso de leitura ao repositório e pode executar os testes. Ele MUST NOT alterar arquivos versionados. Qualquer alteração deixada pelo Revisor MUST ser descartada, e a revisão é registrada com esse aviso.

#### Scenario: Revisor altera um arquivo
- **WHEN** a sessão do Revisor termina deixando um arquivo versionado alterado
- **THEN** a alteração é descartada
- **AND** o veredito é usado normalmente, com o aviso no registro da volta

### Requirement: Veredito estruturado
O Revisor SHALL produzir um veredito legível por máquina:
- **resultado:** "aprovada" ou "devolvida";
- **achados:** uma lista em que cada achado tem severidade ("bloqueante" ou "sugestão"), arquivo, descrição e motivo.

Um veredito "devolvida" MUST ter ao menos um achado bloqueante. Um veredito ausente ou fora do formato MUST fazer a revisão ser refeita uma vez. Se falhar de novo, a revisão é tratada como falha de etapa.

#### Scenario: Veredito válido
- **WHEN** o Revisor termina a sessão
- **THEN** o veredito é lido, validado e registrado na volta de revisão

#### Scenario: Veredito ausente
- **WHEN** a sessão do Revisor termina sem veredito válido duas vezes seguidas
- **THEN** a frente pede a decisão humana de falha de etapa

### Requirement: Revisão contra a change
O Revisor SHALL avaliar a implementação contra os artefatos da change: specs, design e tarefas. Ele também confere se as tarefas marcadas como feitas estão implementadas. Achados que só dizem respeito a estilo MUST ser classificados como "sugestão".

#### Scenario: Cenário da spec sem implementação
- **WHEN** um cenário da spec da change não é atendido pelo código
- **THEN** o veredito é "devolvida", com um achado bloqueante que cita o cenário

### Requirement: Devolução ao Dev
Um veredito "devolvida" SHALL enviar os achados bloqueantes à mesma sessão do Dev, com a instrução de corrigi-los. As sugestões vão junto, marcadas como opcionais. Depois da correção, a conferência do apply MUST passar antes de uma nova revisão, e cada volta MUST ser commitada.

#### Scenario: Volta de correção
- **WHEN** o veredito é "devolvida"
- **THEN** a sessão do Dev recebe os achados
- **AND** depois da conferência e do commit, uma nova volta de revisão começa

### Requirement: Limite de voltas
A revisão SHALL fazer no máximo 3 voltas de devolução. Depois da terceira devolução, a frente MUST pedir uma decisão humana por interrupção, com os achados da última volta. As respostas aceitas são:
- **aceitar como está:** a frente segue para "pronta para integrar".
- **mais uma volta, com orientação:** a orientação e os achados vão para o Dev.
- **abandonar:** a frente termina em "abandonada".

#### Scenario: Voltas esgotadas
- **WHEN** a terceira volta termina com veredito "devolvida"
- **THEN** a frente fica em pausa com uma interrupção do tipo "revisão esgotada"
- **AND** nenhuma quarta revisão começa sem a sua resposta

#### Scenario: Aprovação na segunda volta
- **WHEN** a segunda revisão devolve "aprovada"
- **THEN** a frente termina em "pronta para integrar"
- **AND** o registro mostra duas voltas
