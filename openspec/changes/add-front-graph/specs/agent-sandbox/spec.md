# Spec Delta

## ADDED Requirements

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
