# gateway-setup Specification

## Purpose

Prepara o gateway LiteLLM que dá acesso a modelos para a fábrica. Mantém os segredos gerados localmente separados da configuração do provedor e garante que o gasto de cada modelo seja contabilizado.

## Requirements

### Requirement: Segredos locais gerados automaticamente
A preparação do gateway SHALL gerar a chave mestra e a senha do banco num arquivo de segredos próprio, separado do arquivo de configuração do provedor e com acesso restrito ao dono. Se o arquivo de segredos já existir, a preparação MUST NOT sobrescrever os valores dele.

#### Scenario: Primeira preparação
- **WHEN** a preparação roda sem arquivo de segredos
- **THEN** o arquivo é criado com valores aleatórios e permissão só para o dono

#### Scenario: Preparação repetida
- **WHEN** a preparação roda de novo com o arquivo de segredos existente
- **THEN** os valores existentes continuam iguais
- **AND** o gateway continua conectando ao banco

#### Scenario: Configuração do provedor recriada
- **WHEN** o arquivo de configuração do provedor é recriado a partir do exemplo
- **THEN** a chave mestra e a senha do banco não mudam

### Requirement: Segredos fora do versionamento
O arquivo de segredos e o arquivo de configuração do provedor MUST ficar fora do git, e nenhum dos dois pode aparecer em logs ou relatórios.

#### Scenario: Status do git depois da preparação
- **WHEN** a preparação termina
- **THEN** nenhum dos dois arquivos aparece como rastreável no `git status`

### Requirement: Aliases de modelo por papel
O gateway SHALL expor um alias de modelo para cada papel: Dev, Revisor e Produto. Por padrão, os três apontam para o modelo configurado do provedor, e cada um MUST poder apontar para outro modelo pela configuração.

#### Scenario: Modelo próprio para o Revisor
- **WHEN** a configuração define outro modelo para o Revisor
- **THEN** as chamadas do Revisor usam esse modelo
- **AND** o Dev e o Produto continuam com o modelo padrão

### Requirement: Preço conhecido para cada alias
O gateway SHALL ter um preço por token de entrada e de saída para cada alias. Uma verificação da fábrica MUST reportar como inválido o alias cujo preço seja zero ou desconhecido, porque o gasto dele não seria contabilizado.

#### Scenario: Preço ausente
- **WHEN** um alias não tem preço configurado e o gateway não conhece o modelo
- **THEN** a verificação aponta o alias como sem preço
- **AND** indica as variáveis de preço a preencher
