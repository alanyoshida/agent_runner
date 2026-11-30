# Spec Delta

## MODIFIED Requirements

### Requirement: Iniciar uma frente
O comando `run.start` SHALL iniciar uma execução em segundo plano e responder sem esperar a execução terminar. Ele vale para a frente e para cada template de fluxo servido, e a entrada MUST ser validada contra o que o agente servido declara antes de qualquer efeito. Uma thread MUST ter no máximo uma execução ativa: `run.start` numa thread ocupada ou interrompida MUST ser recusado.

#### Scenario: Início aceito
- **WHEN** um operador envia `run.start` com item, resumo de decisões e um repositório cadastrado a uma thread sem execução
- **THEN** a resposta chega antes de a frente provisionar o sandbox
- **AND** a situação da thread passa a ser "ocupada"

#### Scenario: Thread ocupada
- **WHEN** `run.start` é enviado a uma thread com execução em andamento
- **THEN** o comando é recusado
- **AND** a execução em andamento não é afetada

#### Scenario: Thread interrompida
- **WHEN** `run.start` é enviado a uma thread que aguarda uma decisão humana
- **THEN** o comando é recusado com a indicação de usar `input.respond`

#### Scenario: Início de um template de fluxo
- **WHEN** um operador envia `run.start` a uma thread do agente `network-recon` com `scope: 192.168.10.0/24`
- **THEN** a resposta chega antes de o sandbox ser provisionado
- **AND** a thread registra o template, a versão e os argumentos

#### Scenario: Entrada fora dos parâmetros
- **WHEN** `run.start` a uma thread de `network-recon` não traz o parâmetro obrigatório `scope`
- **THEN** o comando é recusado com o nome do parâmetro, e nenhum recurso é criado

### Requirement: Estrutura do grafo e relatório
O servidor SHALL devolver os nós e as arestas do grafo que serve, com o tipo de cada nó. Para um template de fluxo, os nós MUST corresponder às tarefas do template, com o tipo de cada uma. Para uma frente encerrada, ele SHALL devolver o relatório dela. A rota do relatório MUST NOT aceitar um caminho de arquivo informado pelo cliente.

#### Scenario: Estrutura do grafo da frente
- **WHEN** um cliente pede a estrutura do grafo `frente`
- **THEN** a resposta lista os nós do grafo e as arestas entre eles

#### Scenario: Relatório de frente em andamento
- **WHEN** um cliente pede o relatório de uma frente que ainda não terminou
- **THEN** a resposta informa que o relatório ainda não existe

#### Scenario: Estrutura de um template
- **WHEN** um cliente pede a estrutura de `network-recon` na versão 2
- **THEN** a resposta lista as tarefas da versão 2 como nós, cada uma com o tipo (`agent`, `gate`, `forEach`, `repeatUntil` ou `aggregate`), e as dependências como arestas

### Requirement: Limite de frentes ativas
O servidor SHALL limitar o número de execuções sem estado final, somando as frentes e os Runs de fluxo, a um valor configurável. Iniciar uma execução acima do limite MUST ser recusado com a contagem atual e o limite. Responder a uma execução já iniciada MUST NOT ser recusado por causa do limite.

#### Scenario: Limite atingido
- **WHEN** o limite é 2, há duas frentes sem estado final e um operador inicia uma terceira
- **THEN** o início é recusado com a mensagem "2 de 2 frentes ativas"

#### Scenario: Resposta com o limite atingido
- **WHEN** o limite está atingido e um operador responde a uma interrupção de uma frente em pausa
- **THEN** a resposta é aceita

#### Scenario: Frente e Run de fluxo somados
- **WHEN** o limite é 2, há uma frente e um Run de `network-recon` sem estado final, e um operador inicia outro Run
- **THEN** o início é recusado com a contagem 2 de 2

## ADDED Requirements

### Requirement: Templates servidos como agentes
O servidor SHALL listar entre os seus agentes cada template de fluxo do catálogo, ao lado da frente, com o nome, a descrição, a versão atual e os parâmetros declarados. Um template gravado MUST aparecer na lista sem reiniciar o servidor.

#### Scenario: Template novo na lista
- **WHEN** um operador grava um template novo e, em seguida, lista os agentes
- **THEN** a lista traz a frente e o template novo, com os parâmetros dele
