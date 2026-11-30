# Spec Delta

## Purpose

Impõe pela rede o escopo de um Run que age sobre outras máquinas: o sandbox só alcança o gateway de LLM e o CIDR informado, sem depender do que o prompt pede ao agente e sem que o agente possa mudar as regras.

## ADDED Requirements

### Requirement: Saída restrita ao escopo
O sandbox de um Run cujo template declara escopo de rede SHALL alcançar somente o gateway de LLM e os endereços dentro do CIDR recebido. Qualquer outro destino, inclusive a internet, MUST ser bloqueado.

#### Scenario: Endereço dentro do escopo
- **WHEN** o Run recebe `192.168.10.0/24` e o agente conecta a `192.168.10.15`
- **THEN** a conexão sai do sandbox

#### Scenario: Endereço fora do escopo
- **WHEN** o agente do mesmo Run tenta conectar a `192.168.20.5` ou a um endereço da internet
- **THEN** a conexão é bloqueada

#### Scenario: Gateway de LLM
- **WHEN** o agente chama o modelo
- **THEN** a chamada chega ao gateway

### Requirement: Regras fora do alcance do agente
O agente no sandbox MUST NOT conseguir alterar as regras de saída nem a rota do sandbox, mesmo executando comandos de shell. As regras SHALL ser aplicadas fora do container do agente.

#### Scenario: Tentativa de trocar a rota
- **WHEN** o agente executa um comando que tenta trocar a rota padrão do sandbox
- **THEN** o comando falha por falta de permissão, e o escopo continua o mesmo

### Requirement: Exclusões automáticas
Mesmo dentro do CIDR recebido, a saída SHALL bloquear a máquina que hospeda a fábrica, os endereços de loopback e as redes internas do Docker da própria fábrica.

#### Scenario: Máquina da fábrica dentro do CIDR
- **WHEN** o CIDR `192.168.10.0/24` contém o endereço da máquina da fábrica
- **THEN** as conexões a esse endereço são bloqueadas
- **AND** os demais endereços do CIDR continuam alcançáveis

### Requirement: Escopo visível antes de executar
O servidor SHALL informar, para um CIDR, a quantidade de endereços que ele cobre e as exclusões que serão aplicadas. O formulário de início e a interrupção do primeiro portão do Run MUST mostrar essa informação.

#### Scenario: CIDR largo
- **WHEN** um operador informa `192.168.0.0/16`
- **THEN** o painel mostra "65.536 endereços" antes de iniciar o Run

### Requirement: Sem escopo, sem saída
O sandbox de um Run cujo template não declara escopo de rede SHALL alcançar somente o gateway de LLM.

#### Scenario: Fluxo sem escopo
- **WHEN** um Run de um template sem `egress` tenta conectar a um endereço da rede local
- **THEN** a conexão é bloqueada

### Requirement: Escopo preservado na retomada
O escopo aplicado SHALL ser gravado com o Run. Depois de um reinício, a saída MUST ser recriada a partir do escopo gravado, antes de qualquer tarefa voltar a rodar, e nunca a partir de um valor novo.

#### Scenario: Reinício com saída perdida
- **WHEN** o servidor reinicia e a saída controlada de um Run em pausa não existe mais
- **THEN** a saída é recriada com o mesmo CIDR antes de o Run continuar

#### Scenario: Saída não pode ser recriada
- **WHEN** a recriação da saída falha
- **THEN** o Run não continua e pede uma decisão de falha com a causa

### Requirement: Remoção junto com o sandbox
A saída controlada e a rede interna de um Run SHALL ser removidas quando o sandbox do Run é removido. A limpeza de sandboxes MUST remover também as saídas e redes de Runs encerrados.

#### Scenario: Fim do Run
- **WHEN** um Run termina em "concluída"
- **THEN** não resta saída controlada nem rede interna desse Run

### Requirement: Registro dos destinos
A saída controlada SHALL registrar os destinos das conexões novas que deixou passar e os das que bloqueou. Ao fim do Run, antes de a saída ser removida, o registro MUST ser gravado na pasta da execução e mostrado no relatório.

#### Scenario: Run com tentativa fora do escopo
- **WHEN** o agente conecta a um alvo dentro do escopo e tenta um endereço fora dele
- **THEN** o relatório lista o alvo entre os destinos contatados e o endereço de fora entre os bloqueados

### Requirement: Redes de laboratório
O servidor SHALL aceitar, na configuração, uma lista de redes do Docker que a saída dos Runs também alcança, fora das exclusões, para testes de laboratório. A lista MUST ser vazia por padrão, e ligar uma rede de laboratório MUST NOT mudar a rota padrão da saída.

#### Scenario: Laboratório configurado
- **WHEN** uma rede de laboratório está configurada e o CIDR do Run cobre um container dela
- **THEN** o sandbox alcança esse container, e a API do OpenCode continua respondendo pela saída

#### Scenario: Padrão sem laboratório
- **WHEN** nenhuma rede de laboratório está configurada
- **THEN** as redes do Docker continuam entre as exclusões
