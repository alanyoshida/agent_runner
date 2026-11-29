# run-server Specification

## Purpose
Serve o grafo da frente a operadores e scripts por um recorte do Agent Protocol: inicia execuções em segundo plano, guarda o estado em banco, publica os eventos de cada execução e retoma o que estava em andamento depois de um reinício.

## Requirements

### Requirement: Recorte declarado do Agent Protocol
O servidor SHALL atender às rotas do Agent Protocol para criar, ler e buscar threads, enviar comandos a uma thread, abrir o fluxo de eventos de uma thread, cancelar uma execução e listar agentes. Um comando ou uma rota do protocolo fora do recorte MUST ser recusado com um erro que diz que não é suportado, e nunca ignorado em silêncio.

#### Scenario: Comando suportado
- **WHEN** um cliente autenticado envia `state.get` a uma thread existente
- **THEN** a resposta traz o estado atual da thread

#### Scenario: Comando fora do recorte
- **WHEN** um cliente envia `input.inject` a uma thread
- **THEN** a resposta é um erro que informa que o comando não é suportado
- **AND** o estado da thread não muda

### Requirement: Iniciar uma frente
O comando `run.start` SHALL iniciar uma execução da frente em segundo plano e responder sem esperar a execução terminar. Uma thread MUST ter no máximo uma execução ativa: `run.start` numa thread ocupada ou interrompida MUST ser recusado.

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

### Requirement: Responder a uma interrupção
O comando `input.respond` SHALL entregar uma resposta à interrupção identificada pelo `interrupt_id` e iniciar a execução que a processa. Uma resposta a uma interrupção inexistente ou já respondida MUST ser recusada.

#### Scenario: Resposta aceita
- **WHEN** um operador envia `input.respond` com o `interrupt_id` de uma interrupção pendente e uma resposta válida
- **THEN** a frente continua a partir dessa decisão
- **AND** a interrupção deixa de aparecer como pendente

#### Scenario: Resposta inválida para a frente
- **WHEN** a resposta enviada está fora das aceitas pela interrupção
- **THEN** a thread volta a ficar interrompida, com o motivo da recusa na nova interrupção

#### Scenario: Interrupção já respondida
- **WHEN** `input.respond` chega com um `interrupt_id` que já foi respondido
- **THEN** o comando é recusado
- **AND** nenhuma execução é iniciada

### Requirement: Situação e estado da thread
O servidor SHALL informar, para cada thread, a situação (ociosa, ocupada, interrompida ou erro), os valores do estado da frente e as interrupções pendentes com identificador e conteúdo.

#### Scenario: Thread aguardando decisão
- **WHEN** a frente para na aprovação das specs
- **THEN** a situação da thread é "interrompida"
- **AND** o estado lista uma interrupção pendente com identificador, tipo, contexto e ações aceitas

#### Scenario: Frente encerrada
- **WHEN** a frente termina em "pronta para integrar"
- **THEN** a situação da thread é "ociosa"
- **AND** os valores do estado trazem o estado final

### Requirement: Fluxo de eventos da thread
O servidor SHALL publicar, por thread, eventos no envelope do Agent Protocol, cada um com um número de sequência crescente. O fluxo MUST cobrir: a situação da execução, o início e o fim de cada nó do grafo, o progresso publicado pelos nós, e os pedidos de decisão humana com as respostas aceitas para processamento. O cliente escolhe os canais que quer receber.

#### Scenario: Etapa do agente em andamento
- **WHEN** o Dev executa uma ferramenta durante o apply e um cliente está inscrito nos canais de nós e de progresso
- **THEN** o cliente recebe o início do nó de acompanhamento
- **AND** recebe um evento de progresso com a etapa e o nome da ferramenta

#### Scenario: Pedido de decisão
- **WHEN** a execução para numa interrupção
- **THEN** o fluxo publica um pedido de decisão com o `interrupt_id` e o conteúdo da interrupção
- **AND** publica a situação "interrompida" da execução

#### Scenario: Filtro por canal
- **WHEN** um cliente se inscreve só no canal de pedidos de decisão
- **THEN** ele não recebe eventos de progresso

### Requirement: Reconexão ao fluxo de eventos
O servidor SHALL guardar os eventos de cada thread. Um cliente que abre o fluxo informando o último número de sequência recebido MUST receber, em ordem, todos os eventos posteriores já guardados e, em seguida, os novos.

#### Scenario: Cliente reconecta no meio de uma etapa
- **WHEN** um cliente perde a conexão no evento 40 e reabre o fluxo informando 40
- **THEN** ele recebe os eventos de 41 em diante, sem repetição e sem lacuna

#### Scenario: Cliente abre uma execução antiga
- **WHEN** um cliente abre o fluxo de uma thread desde o início, depois de um reinício do servidor
- **THEN** ele recebe os eventos guardados dessa thread

### Requirement: Estado em banco e retomada ao subir
O servidor SHALL guardar em banco os checkpoints, as threads, as execuções e as interrupções. Ao subir, ele MUST retomar do último checkpoint as execuções que estavam em andamento quando parou, sem que um comando já enviado ao agente seja enviado de novo.

#### Scenario: Reinício durante uma pausa
- **WHEN** o servidor é reiniciado enquanto uma frente aguarda uma decisão
- **THEN** a interrupção continua pendente, com o mesmo `interrupt_id`
- **AND** responder a ela faz a frente continuar no mesmo sandbox e na mesma sessão

#### Scenario: Reinício durante uma etapa do agente
- **WHEN** o servidor é reiniciado enquanto o Dev executa uma etapa
- **THEN** ao subir, o servidor volta a acompanhar a mesma sessão sem ação de um operador
- **AND** o comando da etapa foi enviado uma única vez no total

### Requirement: Instância única
O servidor SHALL recusar a subida quando outra instância já estiver ativa sobre o mesmo banco.

#### Scenario: Segunda instância
- **WHEN** um segundo servidor é iniciado apontando para o banco de um servidor em execução
- **THEN** ele termina com um erro que informa a instância já ativa
- **AND** nenhuma execução é retomada por ele

### Requirement: Interromper a etapa em andamento
O cancelamento de uma execução SHALL fazer a etapa do agente em andamento parar em poucos segundos, sem esperar o fim dela. O pedido MUST ser recusado quando a thread não tem execução ativa.

#### Scenario: Etapa interrompida
- **WHEN** um operador cancela a execução enquanto o Dev executa o apply
- **THEN** a sessão do agente é abortada
- **AND** a frente fica em pausa na decisão de falha de etapa, com a causa "interrompida pelo operador"

#### Scenario: Nada a interromper
- **WHEN** o cancelamento é pedido para uma thread que aguarda uma decisão humana
- **THEN** o pedido é recusado
- **AND** a interrupção continua pendente

### Requirement: Repositórios cadastrados
O servidor SHALL iniciar uma frente somente para um repositório cadastrado na configuração dele, identificado por nome. O servidor MUST listar os nomes cadastrados e MUST recusar um nome desconhecido ou um caminho antes de criar sandbox ou chave.

#### Scenario: Repositório cadastrado
- **WHEN** `run.start` informa o nome de um repositório cadastrado
- **THEN** a frente é iniciada sobre o caminho cadastrado para esse nome

#### Scenario: Caminho livre
- **WHEN** `run.start` informa um caminho do sistema de arquivos em vez de um nome cadastrado
- **THEN** o comando é recusado
- **AND** nenhum sandbox ou chave virtual é criado

### Requirement: Limite de frentes ativas
O servidor SHALL limitar o número de frentes sem estado final a um valor configurável. Iniciar uma frente acima do limite MUST ser recusado com a contagem atual e o limite. Responder a uma frente já iniciada MUST NOT ser recusado por causa do limite.

#### Scenario: Limite atingido
- **WHEN** o limite é 2, há duas frentes sem estado final e um operador inicia uma terceira
- **THEN** o início é recusado com a mensagem "2 de 2 frentes ativas"

#### Scenario: Resposta com o limite atingido
- **WHEN** o limite está atingido e um operador responde a uma interrupção de uma frente em pausa
- **THEN** a resposta é aceita

### Requirement: Lista de execuções e pendências
O servidor SHALL permitir buscar as threads com filtro por situação e SHALL oferecer a lista das interrupções pendentes de todas as threads, cada uma com a thread, o identificador, o tipo e o momento em que foi criada.

#### Scenario: Pendências de várias frentes
- **WHEN** duas frentes aguardam decisão e uma terceira está em andamento
- **THEN** a lista de pendências traz duas entradas, uma por frente em pausa

### Requirement: Estrutura do grafo e relatório
O servidor SHALL devolver os nós e as arestas do grafo que serve. Para uma frente encerrada, ele SHALL devolver o relatório dela. A rota do relatório MUST NOT aceitar um caminho de arquivo informado pelo cliente.

#### Scenario: Estrutura do grafo da frente
- **WHEN** um cliente pede a estrutura do grafo `frente`
- **THEN** a resposta lista os nós do grafo e as arestas entre eles

#### Scenario: Relatório de frente em andamento
- **WHEN** um cliente pede o relatório de uma frente que ainda não terminou
- **THEN** a resposta informa que o relatório ainda não existe

### Requirement: Segredos do servidor
A preparação do servidor SHALL gerar a senha do banco dele e a chave das sessões no arquivo de segredos da fábrica, com acesso restrito ao dono. Ela MUST acrescentar só os valores que faltam e MUST NOT alterar os valores já presentes no arquivo.

#### Scenario: Instalação que já tem o gateway preparado
- **WHEN** a preparação do servidor roda numa instalação cujo arquivo de segredos já tem a chave mestra e a senha do banco do gateway
- **THEN** os segredos do servidor são acrescentados
- **AND** a chave mestra e a senha do gateway ficam iguais

#### Scenario: Preparação repetida
- **WHEN** a preparação do servidor roda pela segunda vez
- **THEN** nenhum valor do arquivo de segredos muda
