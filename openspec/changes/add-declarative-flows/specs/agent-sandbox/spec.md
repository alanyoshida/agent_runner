# Spec Delta

## MODIFIED Requirements

### Requirement: Provisionamento de sandbox sob demanda
O sistema SHALL provisionar, a pedido, um sandbox contendo um servidor OpenCode acessível pela API HTTP e um diretório de trabalho. Para a frente, o diretório de trabalho MUST ser o repositório-alvo, sob git e com o OpenSpec inicializado de forma que os comandos do OpenSpec fiquem disponíveis para o agente. Para um Run de fluxo, o sandbox MUST usar a imagem declarada no template e um diretório de trabalho vazio na pasta da execução.

#### Scenario: Sandbox provisionado com sucesso
- **WHEN** um sandbox é solicitado para uma execução
- **THEN** o sistema devolve o endereço do servidor OpenCode e o caminho do diretório de trabalho
- **AND** o servidor lista os comandos do OpenSpec entre os comandos disponíveis

#### Scenario: Repositório-alvo pronto para uso
- **WHEN** o sandbox termina de ser provisionado
- **THEN** o diretório de trabalho é um repositório git com um commit inicial
- **AND** `openspec list --json` executado nele reporta uma raiz do OpenSpec

#### Scenario: Sandbox de um Run de fluxo
- **WHEN** um sandbox é solicitado para um Run de `network-recon`
- **THEN** o container usa a imagem declarada no template
- **AND** o diretório de trabalho começa vazio, dentro da pasta da execução

### Requirement: Chave virtual por papel
Cada papel que usa o modelo SHALL receber uma chave virtual própria, com orçamento próprio, ligada ao identificador da execução. Na frente, os papéis são o Dev e o Revisor, dentro do sandbox, e o Produto, no orquestrador. Num Run de fluxo, cada agente do fluxo é um papel, com o orçamento declarado no agente. O gasto da execução MUST poder ser lido por papel.

#### Scenario: Gasto por papel
- **WHEN** uma execução termina
- **THEN** o relatório traz o gasto do Dev, do Revisor e do Produto separadamente

#### Scenario: Orçamento do Produto esgotado
- **WHEN** a chave do Produto esgota o orçamento
- **THEN** as chamadas do Dev e do Revisor continuam funcionando

#### Scenario: Chave por agente do fluxo
- **WHEN** um Run de `network-recon` começa
- **THEN** o `recon-planner` e o `recon-scanner` recebem chaves próprias, com o orçamento declarado em cada agente
- **AND** o relatório traz o gasto de cada um separadamente
