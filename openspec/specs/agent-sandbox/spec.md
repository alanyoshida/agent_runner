# agent-sandbox Specification

## Purpose

Fornece o ambiente isolado e descartável onde um agente OpenCode trabalha em um repositório-alvo, com permissões liberadas dentro do sandbox e sem acesso à chave real do provedor de LLM.

## Requirements

### Requirement: Provisionamento de sandbox sob demanda
O sistema SHALL provisionar, a pedido, um sandbox contendo um servidor OpenCode acessível pela API HTTP e um repositório-alvo em um diretório de trabalho. O repositório-alvo MUST estar sob git e com o OpenSpec inicializado de forma que os comandos do OpenSpec fiquem disponíveis para o agente.

#### Scenario: Sandbox provisionado com sucesso
- **WHEN** um sandbox é solicitado para uma execução
- **THEN** o sistema devolve o endereço do servidor OpenCode e o caminho do diretório de trabalho
- **AND** o servidor lista os comandos do OpenSpec entre os comandos disponíveis

#### Scenario: Repositório-alvo pronto para uso
- **WHEN** o sandbox termina de ser provisionado
- **THEN** o diretório de trabalho é um repositório git com um commit inicial
- **AND** `openspec list --json` executado nele reporta uma raiz do OpenSpec

### Requirement: Prontidão antes do uso
O sistema SHALL devolver um sandbox somente depois que o servidor OpenCode responder a requisições. Se o servidor não ficar pronto dentro do prazo configurado, o provisionamento MUST falhar com um erro que identifique a causa e MUST remover o que foi criado.

#### Scenario: Servidor não fica pronto
- **WHEN** o servidor OpenCode não responde dentro do prazo de prontidão
- **THEN** o provisionamento falha com um erro que inclui a saída recente do container
- **AND** nenhum container ou chave virtual da tentativa permanece ativo

### Requirement: Credencial de LLM por chave virtual
O sandbox MUST acessar modelos de LLM somente por meio do gateway, usando uma chave virtual exclusiva da execução e com orçamento máximo. A chave real do provedor MUST NOT estar presente no sandbox, nem em variáveis de ambiente, nem em arquivos.

#### Scenario: Chave real ausente do sandbox
- **WHEN** o ambiente e os arquivos de configuração do sandbox são inspecionados
- **THEN** a chave real do provedor não é encontrada
- **AND** a credencial de LLM presente é a chave virtual da execução

#### Scenario: Orçamento esgotado
- **WHEN** o gasto da chave virtual atinge o orçamento máximo
- **THEN** o gateway recusa novas requisições dessa chave
- **AND** as demais execuções não são afetadas

### Requirement: Permissões liberadas dentro do sandbox
O agente no sandbox SHALL editar arquivos e executar comandos de shell sem solicitar aprovação. O sistema MUST tratar qualquer pedido de permissão emitido pelo servidor OpenCode como um defeito de configuração do sandbox.

#### Scenario: Agente edita e executa sem pedir aprovação
- **WHEN** o agente edita um arquivo e executa um comando de shell durante uma etapa
- **THEN** as duas ações são executadas sem que um pedido de permissão seja emitido

### Requirement: Isolamento do sandbox
O sandbox SHALL executar como usuário sem privilégios de root, com limites de CPU e memória. O servidor OpenCode MUST ser alcançável somente a partir da máquina local e MUST usar portas que não conflitem com servidores já em execução nela.

#### Scenario: Servidor não exposto à rede
- **WHEN** o sandbox está em execução
- **THEN** o servidor OpenCode não aceita conexões vindas de outras máquinas da rede

#### Scenario: Porta padrão já ocupada
- **WHEN** já existe um servidor OpenCode na porta 4096 da máquina
- **THEN** o sandbox é provisionado em outra porta
- **AND** o servidor existente continua em execução sem alteração

### Requirement: Remoção e limpeza
O sistema SHALL identificar cada sandbox pelo identificador da execução. A remoção MUST encerrar o container e revogar a chave virtual, preservando o diretório de trabalho para inspeção. O sistema SHALL oferecer a limpeza de sandboxes que pertençam a execuções já encerradas.

#### Scenario: Remoção ao fim da execução
- **WHEN** um sandbox é removido
- **THEN** o container deixa de existir
- **AND** a chave virtual passa a ser recusada pelo gateway
- **AND** o diretório de trabalho continua disponível no disco

#### Scenario: Sandbox órfão
- **WHEN** a limpeza é executada e existe um sandbox cuja execução não está mais ativa
- **THEN** esse sandbox é removido e sua chave virtual é revogada
- **AND** sandboxes de execuções ativas são mantidos

### Requirement: Reconexão a um sandbox existente
O sistema SHALL permitir reencontrar, pelo identificador da execução, um sandbox já provisionado, com o endereço e as credenciais de acesso ao servidor OpenCode. Isso vale também depois de um reinício do orquestrador. As credenciais de acesso MUST ficar fora do estado salvo em checkpoint, num arquivo com acesso restrito ao dono.

#### Scenario: Orquestrador reiniciado
- **WHEN** o orquestrador reinicia enquanto um sandbox está em execução
- **THEN** o sandbox é reencontrado pelo identificador da execução
- **AND** o servidor OpenCode responde às credenciais recuperadas

#### Scenario: Sandbox perdido
- **WHEN** o sandbox de uma execução não existe mais ao ser reencontrado
- **THEN** o sistema informa que o sandbox foi perdido
- **AND** o último commit conferido continua disponível no diretório de trabalho

### Requirement: Sandbox em pausa é preservado
O sistema MUST manter o sandbox de uma execução que aguarda decisão humana, por tempo indefinido. A limpeza de sandboxes MUST remover somente os sandboxes cuja execução chegou a um estado final ou não tem mais registro.

#### Scenario: Limpeza com frente em pausa
- **WHEN** a limpeza é executada enquanto uma frente aguarda resposta humana há horas
- **THEN** o sandbox dessa frente e a sua chave virtual continuam ativos

### Requirement: Gasto contabilizável antes do uso
O provisionamento SHALL verificar que cada modelo que a execução vai usar tem preço conhecido pelo gateway. Se algum modelo não tiver preço, o provisionamento MUST falhar antes de criar o container, porque sem preço o orçamento da chave virtual não corta nada.

#### Scenario: Modelo sem preço
- **WHEN** o modelo de um papel não tem preço conhecido pelo gateway
- **THEN** o provisionamento falha com um erro que identifica o modelo
- **AND** nenhum container é criado e nenhuma chave virtual fica ativa

### Requirement: Chave virtual por papel
Cada papel que usa o modelo SHALL receber uma chave virtual própria, com orçamento próprio, ligada ao identificador da execução. Os papéis são o Dev e o Revisor, dentro do sandbox, e o Produto, no orquestrador. O gasto da execução MUST poder ser lido por papel.

#### Scenario: Gasto por papel
- **WHEN** uma execução termina
- **THEN** o relatório traz o gasto do Dev, do Revisor e do Produto separadamente

#### Scenario: Orçamento do Produto esgotado
- **WHEN** a chave do Produto esgota o orçamento
- **THEN** as chamadas do Dev e do Revisor continuam funcionando
