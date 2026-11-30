# Spec Delta

## Purpose

Fornece um fluxo declarado de reconhecimento de rede, pronto para uso, que inventaria hosts e serviços expostos dentro de um CIDR autorizado e entrega um relatório. Serve também de exemplo completo da paleta de tarefas.

## ADDED Requirements

### Requirement: Fluxo de reconhecimento disponível
O sistema SHALL oferecer o template `network-recon`, com os agentes `recon-planner` e `recon-scanner`, os esquemas de saída e a imagem de sandbox. A preparação do servidor MUST cadastrá-los quando ainda não existirem e MUST NOT sobrescrever versões editadas pelo time.

#### Scenario: Primeira preparação
- **WHEN** o servidor é preparado sem o template `network-recon` no catálogo
- **THEN** o template e os dois agentes passam a existir na versão 1

#### Scenario: Template já editado
- **WHEN** o servidor é preparado com o `recon-scanner` já na versão 3
- **THEN** o agente continua na versão 3

### Requirement: Parâmetros do reconhecimento
O template `network-recon` SHALL receber o escopo como parâmetro obrigatório do tipo `cidr` e o objetivo como texto com valor padrão. O escopo MUST ser o escopo de rede do sandbox.

#### Scenario: Run sem escopo
- **WHEN** um operador inicia `network-recon` sem informar `scope`
- **THEN** o início é recusado com o nome do parâmetro obrigatório

### Requirement: Plano aprovado antes de varrer
O fluxo SHALL começar com o planejador propondo a lista de alvos dentro do escopo, cada um com as técnicas previstas, e MUST pausar num portão de aprovação antes de qualquer varredura. Um alvo fora do escopo no plano MUST ser recusado como saída inválida.

#### Scenario: Plano com alvo fora do escopo
- **WHEN** o planejador inclui `10.0.0.5` num plano de um Run com escopo `192.168.10.0/24`
- **THEN** a saída do planejador é recusada, e ele é retomado com o alvo que não cabe no escopo

#### Scenario: Portão mostra o plano
- **WHEN** o Run chega ao portão de aprovação
- **THEN** a interrupção mostra os alvos, as técnicas e a quantidade de endereços do escopo

### Requirement: Varredura por alvo em paralelo
Depois da aprovação, o fluxo SHALL varrer cada alvo do plano num ramo próprio, com o paralelismo declarado no template. Cada ramo MUST gravar os achados do alvo, com hosts, portas, serviços e versões encontrados e a evidência de cada um.

#### Scenario: Achado de um alvo
- **WHEN** o ramo do alvo `192.168.10.15` termina
- **THEN** o arquivo de achados desse alvo lista as portas abertas com o serviço e a linha de evidência da ferramenta

### Requirement: Voltas de aprofundamento
O fluxo SHALL consolidar os achados de cada volta e repetir a varredura dos pontos que o consolidado marcar como incompletos, até que nada falte ou até o máximo de voltas declarado.

#### Scenario: Segunda volta
- **WHEN** o consolidado da 1ª volta marca o serviço da porta 8443 de um host como não identificado
- **THEN** a 2ª volta varre só esse ponto

### Requirement: Reconhecimento sem exploração
Os agentes do fluxo SHALL se limitar a descoberta de hosts, portas, serviços e versões. A imagem de sandbox do fluxo MUST NOT trazer ferramentas de exploração, e os system prompts MUST proibir tentativas de autenticação e de exploração.

#### Scenario: Ferramentas da imagem
- **WHEN** a imagem do fluxo é inspecionada
- **THEN** ela traz ferramentas de descoberta e de resolução de nomes, e nenhuma ferramenta de exploração ou de força bruta

### Requirement: Relatório do reconhecimento
O relatório SHALL listar, por host, as portas, os serviços e as versões encontrados, com a evidência, os alvos não alcançados com o motivo, o escopo usado e quem aprovou o plano.

#### Scenario: Alvo não alcançado
- **WHEN** um ramo foi deixado de fora por `continue-without`
- **THEN** o relatório lista esse alvo como não alcançado, com a causa
