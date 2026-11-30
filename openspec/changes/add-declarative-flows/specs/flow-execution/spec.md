# Spec Delta

## Purpose

Executa um fluxo declarado com as mesmas garantias da frente da fábrica: cada tarefa de agente conferida pelo que produziu, pausa humana, paralelismo controlado, retomada após reinício e um relatório que diz o que foi usado e quem decidiu.

## ADDED Requirements

### Requirement: Execução compilada do template
O sistema SHALL executar um Run a partir da versão do `FlowTemplate` fixada nele, respeitando as dependências entre tarefas. Tarefas cujas dependências terminaram MAY rodar ao mesmo tempo. Um template válido para gravação MUST ser executável sem mudança no código do servidor.

#### Scenario: Ordem pelas dependências
- **WHEN** um Run do template com `plan`, `approve-plan`, `scan`, `aggregate` e `report` começa
- **THEN** `plan` executa primeiro, e `report` só começa depois de `aggregate` terminar

#### Scenario: Template novo sem código novo
- **WHEN** um operador grava um template novo, com tarefas dos tipos da paleta, e inicia um Run dele
- **THEN** o Run executa sem que o servidor seja reiniciado ou alterado

### Requirement: Versões congeladas no início do Run
O Run SHALL usar a versão do template fixada nele e as versões dos agentes vigentes no momento em que começa, até o fim. Uma edição de template ou de agente durante o Run MUST NOT alterar o Run em andamento.

#### Scenario: Agente editado durante um Run
- **WHEN** o system prompt do `recon-scanner` é editado enquanto um Run está no `forEach`
- **THEN** os ramos seguintes desse Run usam o system prompt da versão congelada
- **AND** o próximo Run usa a versão nova

### Requirement: Tarefa de agente conferida pela saída
Uma tarefa `agent` SHALL enviar o texto da tarefa, com as expressões resolvidas, a uma sessão do agente no sandbox, sob o system prompt e o modelo do agente. A tarefa só termina quando o arquivo de saída declarado existe e passa no esquema. Quando não passa, o agente MUST ser retomado com o erro de validação.

#### Scenario: Saída válida
- **WHEN** o agente grava `plan.json` conforme o esquema e termina a sessão
- **THEN** a tarefa termina, e o conteúdo do arquivo fica disponível para as tarefas seguintes

#### Scenario: Saída fora do esquema
- **WHEN** o agente grava `plan.json` sem o campo obrigatório `targets`
- **THEN** a mesma sessão recebe uma mensagem com o erro de validação e o caminho do campo
- **AND** a tarefa continua até a saída passar ou as retomadas acabarem

### Requirement: Falha de tarefa vira decisão humana
Quando uma tarefa `agent` fora de um `forEach` termina em erro, tempo esgotado ou saída inválida depois de esgotar as retomadas, ou é interrompida pelo operador, o Run SHALL pedir uma decisão humana com a causa. As ações aceitas são `retry`, com orientação opcional, e `abort`.

#### Scenario: Nova tentativa resolve
- **WHEN** a tarefa `report` falha por tempo esgotado e o operador responde `retry` com uma orientação
- **THEN** a mesma sessão recebe a orientação e continua a tarefa

#### Scenario: Abortar
- **WHEN** o operador responde `abort` a uma falha de tarefa
- **THEN** o Run termina no estado final "abortada", com a causa da falha no relatório

### Requirement: Portão humano
Uma tarefa `gate` SHALL pausar o Run com uma interrupção que traz o contexto declarado e as ações aceitas, com os seus campos. A ação escolhida e os valores dos campos MUST ficar disponíveis para as tarefas seguintes. Uma ação de rejeição MUST encerrar o Run no estado final "rejeitada".

#### Scenario: Aprovação do plano
- **WHEN** o Run chega a `approve-plan` e o operador responde `approve`
- **THEN** o Run segue para as tarefas que dependem de `approve-plan`

#### Scenario: Ajuste do plano
- **WHEN** o operador responde `adjust` com a orientação "inclua só a faixa .32/28"
- **THEN** a tarefa declarada para o ajuste é executada de novo com essa orientação, e o portão volta a pausar

#### Scenario: Rejeição
- **WHEN** o operador responde `reject`
- **THEN** o Run termina em "rejeitada", e o sandbox é removido

### Requirement: forEach em paralelo
Uma tarefa `forEach` SHALL executar a tarefa interna uma vez por item da lista resolvida. No máximo o número declarado de ramos MUST rodar ao mesmo tempo, cada um numa sessão própria do mesmo sandbox. Uma lista vazia MUST terminar o `forEach` sem ramos e sem erro.

#### Scenario: Paralelismo respeitado
- **WHEN** a lista tem 10 alvos e o paralelismo declarado é 4
- **THEN** nunca há mais de 4 sessões do agente da tarefa ativas ao mesmo tempo
- **AND** os 10 ramos acabam executados

#### Scenario: Lista vazia
- **WHEN** o plano aprovado não tem nenhum alvo
- **THEN** o `forEach` termina sem ramos, e o Run segue para a tarefa seguinte

### Requirement: Falha de ramos decidida no fim
A falha de um ramo do `forEach` MUST NOT parar os outros ramos. Quando todos terminam e algum falhou, o Run SHALL pedir uma única decisão humana, com o resumo dos ramos e a causa de cada falha. As ações aceitas são `retry-failed`, `continue-without` e `abort`.

#### Scenario: Um alvo fora do ar
- **WHEN** 4 ramos rodam e o ramo do alvo `10.0.1.20` termina em tempo esgotado
- **THEN** os outros 3 ramos terminam normalmente
- **AND** o Run pede uma decisão que mostra "3 de 4 concluídos" e a causa do ramo que falhou

#### Scenario: Seguir sem os que falharam
- **WHEN** o operador responde `continue-without`
- **THEN** a tarefa seguinte recebe só as saídas dos ramos concluídos
- **AND** o relatório registra os ramos que ficaram de fora e a causa

#### Scenario: Refazer os que falharam
- **WHEN** o operador responde `retry-failed`
- **THEN** só os ramos que falharam voltam a rodar
- **AND** as saídas dos ramos concluídos são mantidas

### Requirement: repeatUntil com limite
Uma tarefa `repeatUntil` SHALL executar o bloco interno e avaliar a condição ao fim de cada volta, parando quando ela for verdadeira ou quando o máximo de voltas for atingido. Atingir o máximo MUST seguir o Run normalmente e MUST ficar registrado no relatório.

#### Scenario: Condição satisfeita
- **WHEN** ao fim da 2ª volta a saída `consolidated.json` tem `complete: true`
- **THEN** o bloco não roda uma 3ª volta, e o Run segue para a tarefa seguinte

#### Scenario: Máximo atingido
- **WHEN** o máximo é 3 e a condição continua falsa depois da 3ª volta
- **THEN** o Run segue para a tarefa seguinte
- **AND** o relatório registra que o máximo de voltas foi atingido

### Requirement: Agregação
Uma tarefa `aggregate` SHALL entregar ao agente as saídas da tarefa de origem, inclusive todas as saídas dos ramos concluídos de um `forEach`, e só termina quando a saída consolidada passa no esquema dela.

#### Scenario: Achados consolidados
- **WHEN** o `forEach` `scan` termina com 3 arquivos de achados
- **THEN** o agente da agregação recebe os 3 achados
- **AND** a tarefa termina com `consolidated.json` válido

### Requirement: Retomada e interrupção nos fluxos
Os Runs de fluxo SHALL seguir as garantias das execuções do servidor: retomar do último checkpoint depois de um reinício, sem reenviar um texto já enviado a uma sessão, e parar a tarefa de agente em andamento a pedido do operador. Num `forEach`, a interrupção MUST parar todos os ramos ativos.

#### Scenario: Reinício no meio do forEach
- **WHEN** o servidor reinicia com 2 ramos concluídos e 2 em andamento
- **THEN** os 2 ramos em andamento continuam nas mesmas sessões, sem receber o texto de novo
- **AND** os 2 concluídos não voltam a rodar

#### Scenario: Interrupção com vários ramos
- **WHEN** o operador interrompe a etapa com 3 ramos do `forEach` ativos
- **THEN** os 3 ramos param como "interrompidos", e os já concluídos são mantidos
- **AND** o Run pede a decisão dos ramos que não terminaram

### Requirement: Relatório do Run
Ao terminar, o Run SHALL gravar um relatório em Markdown que traz o template e a versão, as versões dos agentes, os argumentos recebidos, o estado final, cada tarefa com resultado e tempo, as decisões humanas com autor e o gasto por agente. A saída da última tarefa MAY ser incluída como o corpo principal do relatório.

#### Scenario: Run concluído
- **WHEN** um Run do `network-recon` termina
- **THEN** o relatório mostra `network-recon` com a versão, as versões de `recon-planner` e `recon-scanner`, o CIDR recebido, o gasto de cada agente e quem aprovou o plano

### Requirement: Estados finais do Run
Um Run SHALL terminar num destes estados finais: "concluída", "rejeitada", "abortada" ou "falha", este quando o Run não consegue continuar, como num provisionamento recusado. Em todos eles, o sandbox e a saída controlada MUST ser removidos, as chaves virtuais revogadas e as saídas das tarefas preservadas na pasta da execução.

#### Scenario: Run abortado
- **WHEN** o operador responde `abort` numa decisão de falha de ramos
- **THEN** o Run termina em "abortada"
- **AND** os arquivos de saída já gravados continuam na pasta da execução
