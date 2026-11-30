# Spec Delta

## Purpose

Guarda no servidor os templates de fluxo e os agentes, com as versões deles, e os oferece pela API para o portal e para scripts: criar, ler, importar e exportar documentos e iniciar Runs a partir de um template com argumentos.

## ADDED Requirements

### Requirement: Catálogo guardado no servidor
O servidor SHALL guardar no banco dele os `FlowTemplate` e os `Agent`, com todas as versões. O catálogo MUST sobreviver a um reinício do servidor.

#### Scenario: Catálogo depois de reinício
- **WHEN** o servidor reinicia com 2 templates e 3 agentes cadastrados
- **THEN** os mesmos templates e agentes continuam disponíveis, com as mesmas versões

### Requirement: Listar e ler documentos
A API SHALL listar os templates e os agentes, cada um com o nome, a versão atual e o momento da última gravação, e SHALL devolver um documento numa versão escolhida ou na atual.

#### Scenario: Ler uma versão antiga
- **WHEN** um cliente pede a versão 2 do template `network-recon`, que está na versão 4
- **THEN** a resposta traz o documento como ele era na versão 2

### Requirement: Gravar por YAML ou JSON
A API SHALL aceitar um documento em YAML ou em JSON para criar ou atualizar um template ou um agente, aplicando a validação completa da definição de fluxos. A resposta MUST trazer a versão resultante.

#### Scenario: Importação de um template em YAML
- **WHEN** um operador envia o YAML de um `FlowTemplate` válido que ainda não existe
- **THEN** o template é criado na versão 1

#### Scenario: Importação inválida
- **WHEN** o YAML enviado tem uma dependência inexistente
- **THEN** a gravação é recusada com a lista de erros, e nada muda no catálogo

### Requirement: Exportar documentos
A API SHALL exportar um template ou um agente, numa versão escolhida, em YAML. Importar o YAML exportado MUST reproduzir o mesmo conteúdo.

#### Scenario: Exportar e importar noutro servidor
- **WHEN** o template `network-recon` é exportado e importado num servidor sem ele
- **THEN** o template importado tem o mesmo conteúdo do exportado

### Requirement: Iniciar um Run a partir de um template
O servidor SHALL iniciar um Run a partir de um template pelo nome, opcionalmente numa versão, com os argumentos informados. Os argumentos MUST ser validados contra os parâmetros declarados antes de criar sandbox, rede ou chave. Sem versão informada, vale a versão atual no momento do início.

#### Scenario: Run com argumentos
- **WHEN** um operador inicia `network-recon` com `scope: 192.168.10.0/24`
- **THEN** o Run começa com a versão atual do template e esse argumento

#### Scenario: Argumento desconhecido
- **WHEN** o início traz o argumento `target`, que o template não declara
- **THEN** o início é recusado com o nome do argumento, e nenhum recurso é criado

### Requirement: Documento em uso não é removido
O servidor SHALL permitir remover um template ou um agente. A remoção MUST ser recusada enquanto houver Run sem estado final que use o documento, e a remoção de um agente MUST ser recusada enquanto a versão atual de algum template o referenciar.

#### Scenario: Agente referenciado
- **WHEN** um operador tenta remover o `recon-scanner`, referenciado pela versão atual do `network-recon`
- **THEN** a remoção é recusada com o nome do template que o usa

### Requirement: Acesso ao catálogo exige identidade
As rotas do catálogo SHALL exigir a mesma identidade e o mesmo papel de operador das demais rotas do servidor. Cada gravação MUST registrar quem gravou.

#### Scenario: Gravação sem sessão
- **WHEN** um cliente sem sessão nem token tenta gravar um agente
- **THEN** a resposta é 401, e nada muda no catálogo

#### Scenario: Autor da versão
- **WHEN** a operadora `ana` grava a versão 4 de um agente
- **THEN** a versão 4 registra `ana` como autora
