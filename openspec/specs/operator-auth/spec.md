# operator-auth Specification

## Purpose
Garante que só operadores autorizados alcancem o servidor de execuções: login por OIDC com o provedor de identidade do time, um papel exigido, sessão para o painel, token para scripts e a identidade de quem age disponível para o registro das decisões.

## Requirements

### Requirement: Login do painel por OIDC
O servidor SHALL autenticar quem usa o painel pelo fluxo Authorization Code com PKCE contra o provedor OIDC configurado. Depois do login, o servidor MUST manter a sessão do lado dele e identificar o navegador por um cookie inacessível a scripts da página. O token do provedor MUST NOT ser entregue ao navegador.

#### Scenario: Primeiro acesso
- **WHEN** uma pessoa sem sessão abre o painel
- **THEN** ela é levada à tela de login do provedor
- **AND** depois de autenticar-se, volta ao painel com uma sessão válida

#### Scenario: Token fora do navegador
- **WHEN** o login termina
- **THEN** nenhuma resposta do servidor ao navegador contém o token de acesso nem o de renovação

### Requirement: Papel de operador exigido
O servidor SHALL aceitar somente identidades que tragam o papel de operador configurado. Uma pessoa autenticada sem o papel MUST ser recusada, com uma mensagem que diz qual papel falta, e MUST NOT receber uma sessão.

#### Scenario: Pessoa sem o papel
- **WHEN** uma pessoa do realm sem o papel de operador conclui o login
- **THEN** o servidor recusa o acesso e informa o papel exigido
- **AND** nenhuma sessão é criada

#### Scenario: Pessoa com o papel
- **WHEN** uma pessoa com o papel de operador conclui o login
- **THEN** ela vê e opera todas as execuções

### Requirement: Token para scripts
O servidor SHALL aceitar, no lugar da sessão, um token de acesso do mesmo provedor no cabeçalho `Authorization`. O token MUST ser recusado se a assinatura, o emissor, a audiência ou a validade não conferirem, ou se não trouxer o papel de operador.

#### Scenario: Token válido
- **WHEN** um script envia um comando com um token válido que traz o papel de operador
- **THEN** o comando é aceito e atribuído à identidade do token

#### Scenario: Token expirado
- **WHEN** um script envia um comando com um token expirado
- **THEN** a resposta é "não autenticado"
- **AND** o comando não tem efeito

#### Scenario: Token de outro emissor
- **WHEN** um script envia um token assinado por um emissor diferente do configurado
- **THEN** a resposta é "não autenticado"

### Requirement: Toda rota exige identidade
Todas as rotas do servidor SHALL exigir uma identidade válida, inclusive o fluxo de eventos e os arquivos do painel. As únicas exceções MUST ser a verificação de saúde e as rotas do próprio login.

#### Scenario: Fluxo de eventos sem identidade
- **WHEN** um cliente sem sessão e sem token abre o fluxo de eventos de uma thread
- **THEN** a resposta é "não autenticado"
- **AND** nenhum evento é entregue

#### Scenario: Verificação de saúde
- **WHEN** um cliente sem identidade consulta a verificação de saúde
- **THEN** a resposta informa só se o servidor está no ar

### Requirement: Falha fechada na configuração
O servidor MUST NOT ter um modo sem autenticação. Se a configuração do provedor estiver ausente ou incompleta, ou se o provedor não puder ser consultado na subida, o servidor SHALL terminar com um erro que aponta o que falta, sem atender a nenhuma requisição.

#### Scenario: Segredo do cliente ausente
- **WHEN** o servidor é iniciado sem o segredo do cliente OIDC
- **THEN** ele termina com um erro que nomeia a variável ausente
- **AND** nenhuma porta fica aberta

#### Scenario: Provedor inalcançável na subida
- **WHEN** o servidor é iniciado e o endereço do provedor não responde
- **THEN** ele termina com erro, sem aceitar requisições

### Requirement: Exposição na rede
O servidor SHALL escutar somente no endereço de loopback, a menos que outro endereço seja pedido de forma explícita. Ele MUST recusar a subida quando o endereço público configurado usa `http` e não é de loopback.

#### Scenario: Padrão
- **WHEN** o servidor é iniciado sem opção de endereço
- **THEN** ele só é alcançável a partir da própria máquina

#### Scenario: Endereço público sem TLS
- **WHEN** o endereço público configurado é `http://fabrica.exemplo`
- **THEN** o servidor termina com um erro que pede `https`

### Requirement: Proteção contra requisição forjada
Uma requisição que altera estado e se identifica por cookie SHALL trazer um cabeçalho próprio do painel. Sem ele, a requisição MUST ser recusada. Requisições identificadas por token no cabeçalho `Authorization` não precisam dele.

#### Scenario: Formulário de outro site
- **WHEN** um navegador com sessão válida envia um comando a partir de outro site, sem o cabeçalho do painel
- **THEN** o comando é recusado e não tem efeito

### Requirement: Fim da sessão
A sessão SHALL expirar depois de um prazo configurável e SHALL poder ser encerrada pela própria pessoa. Depois do fim, o cookie antigo MUST ser recusado.

#### Scenario: Sair
- **WHEN** uma pessoa escolhe sair no painel
- **THEN** a sessão é encerrada no servidor
- **AND** uma requisição com o cookie antigo recebe "não autenticado"

#### Scenario: Sessão expirada no meio de uma resposta
- **WHEN** uma pessoa envia a resposta de uma pendência com a sessão expirada
- **THEN** a resposta é recusada sem efeito na frente
- **AND** a pendência continua disponível depois de um novo login

### Requirement: Identidade de quem age
O servidor SHALL associar a cada início de frente, resposta a interrupção e cancelamento o identificador estável e o nome de usuário de quem fez a requisição, e SHALL informar a uma pessoa autenticada qual é a identidade dela.

#### Scenario: Quem sou eu
- **WHEN** uma pessoa autenticada consulta a própria identidade
- **THEN** a resposta traz o nome de usuário e os papéis reconhecidos

#### Scenario: Ação atribuída
- **WHEN** a operadora `ana` responde a uma interrupção
- **THEN** o registro da interrupção guarda `ana` como quem respondeu e o momento da resposta

### Requirement: Segredos fora dos registros
O segredo do cliente OIDC, os tokens e os identificadores de sessão MUST NOT aparecer em logs, em eventos, no estado das threads nem em relatórios.

#### Scenario: Erro no retorno do login
- **WHEN** a troca do código por token falha
- **THEN** o log registra o erro sem o código, sem o segredo do cliente e sem token
