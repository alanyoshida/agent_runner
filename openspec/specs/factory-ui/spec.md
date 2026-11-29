# factory-ui Specification

## Purpose

Interface local da fábrica para acompanhar e conduzir frentes de trabalho: grafo ao vivo, conversa de cada agente e resposta às pausas humanas, sem depender de serviços fora da máquina.

## Requirements

### Requirement: Acesso só local
A interface SHALL ser servida somente no endereço de loopback da máquina e MUST funcionar sem acesso à internet. A página e seus recursos (scripts, estilos e fontes) MUST vir do próprio servidor local, sem analytics nem serviços de terceiros.

#### Scenario: Acesso por outra máquina
- **WHEN** outra máquina da rede tenta abrir a interface
- **THEN** a conexão é recusada

#### Scenario: Máquina sem internet
- **WHEN** a interface é aberta numa máquina sem acesso à internet, com o `langgraph dev` local no ar
- **THEN** todas as telas carregam e funcionam

### Requirement: Proteção contra uso por outros sites
A interface MUST recusar requisições que alteram estado (iniciar frente, responder a uma pausa) quando vierem de outra origem que não a própria interface. Ela MUST recusar também qualquer requisição cujo cabeçalho `Host` não seja o endereço local da interface.

#### Scenario: Site malicioso tenta iniciar uma frente
- **WHEN** uma página de outro site, aberta no navegador, envia uma requisição para iniciar uma frente na interface local
- **THEN** a requisição é recusada e nenhuma frente é criada

#### Scenario: Ataque por DNS rebinding
- **WHEN** chega uma requisição com um cabeçalho `Host` diferente do endereço local da interface
- **THEN** a requisição é recusada

### Requirement: Credenciais fora do navegador
As credenciais dos sandboxes (senha do servidor OpenCode e chaves virtuais) MUST NOT ser enviadas ao navegador. Nenhuma resposta da interface pode contê-las.

#### Scenario: Conversa de um agente em andamento
- **WHEN** a interface mostra a conversa do Dev de uma frente com sandbox ativo
- **THEN** nenhuma resposta recebida pelo navegador contém a senha do sandbox nem as chaves virtuais da frente

### Requirement: Lista de frentes
A interface SHALL listar as frentes conhecidas pelo servidor do grafo. Para cada uma, MUST mostrar:
- identificador e título do item;
- estado: em andamento, em pausa, encerrada com estado final, ou com erro;
- etapa atual;
- gasto até o momento.

As frentes em pausa MUST se destacar das demais.

#### Scenario: Frente em pausa na lista
- **WHEN** uma frente aguarda uma resposta humana
- **THEN** a lista a mostra como "em pausa", com o tipo da pausa

### Requirement: Iniciar frente
A interface SHALL permitir iniciar uma frente informando o item de roadmap, o resumo de decisões (opcional) e o caminho do repositório-alvo. Depois de iniciada, a interface MUST levar à visão da frente.

#### Scenario: Frente iniciada pelo formulário
- **WHEN** você preenche o item e o repositório-alvo e confirma
- **THEN** uma frente nova começa no servidor do grafo
- **AND** a interface abre a visão dessa frente

#### Scenario: Entrada recusada pela frente
- **WHEN** o repositório informado não tem OpenSpec
- **THEN** a visão da frente mostra o estado final "falha" com a causa informada pela frente

### Requirement: Grafo da frente ao vivo
A visão de uma frente SHALL mostrar o grafo com todos os nós e arestas da frente. Cada nó MUST indicar um destes estados:
- não visitado;
- visitado;
- em execução;
- em pausa;
- final.

A visão MUST se atualizar sozinha, no máximo 3 segundos depois de uma mudança na frente.

#### Scenario: Nó em execução
- **WHEN** o Dev executa o apply
- **THEN** o nó de acompanhamento do Dev aparece como "em execução"
- **AND** os nós já percorridos aparecem como visitados

#### Scenario: Frente pausa
- **WHEN** a frente para numa interrupção
- **THEN** em até 3 segundos o nó da interrupção aparece como "em pausa", com destaque visual

### Requirement: Responder a uma pausa pelo nó
Clicar num nó em pausa SHALL abrir o formulário da interrupção daquele tipo junto com o contexto dela. Os tipos são pergunta, aprovação das specs, revisão esgotada e falha de etapa. O formulário MUST oferecer só as respostas aceitas pela interrupção e MUST enviar a resposta no formato que a frente espera. Se a frente recusar a resposta, a interface MUST mostrar o motivo e manter o formulário aberto.

#### Scenario: Aprovação das specs
- **WHEN** você clica no nó pausado de aprovação das specs
- **THEN** a interface mostra:
  - a proposal e as specs da change;
  - a pré-revisão do Agente de Produto;
  - as opções aprovar, ajustar (com campo de orientação) e rejeitar.

#### Scenario: Pergunta com respostas do Produto
- **WHEN** você abre uma pausa de pergunta com três perguntas, duas já respondidas pelo Agente de Produto
- **THEN** as duas aparecem com a resposta e a fonte, sem campo para responder
- **AND** só a pergunta aguardando você tem campo, com as opções do Dev e a possibilidade de texto livre quando a pergunta aceita

#### Scenario: Resposta recusada
- **WHEN** a frente recusa a resposta enviada
- **THEN** a interface mostra o motivo da recusa e mantém o formulário com o que você preencheu

### Requirement: Chat por agente
A visão de uma frente SHALL mostrar a conversa de cada agente:
- o Dev, numa conversa só;
- o Revisor, uma conversa por volta;
- o Agente de Produto, com as respostas, as fontes citadas e a pré-revisão.

O chat MUST mostrar as mensagens, as chamadas de ferramenta e as perguntas do agente, e MUST se atualizar sozinho enquanto o agente trabalha. O chat é somente leitura: o único jeito de escrever é responder a uma pausa.

#### Scenario: Chat ao vivo do Dev
- **WHEN** o Dev executa uma etapa
- **THEN** o chat do Dev mostra as novas mensagens e as chamadas de ferramenta em até 3 segundos

#### Scenario: Chat depois do fim da frente
- **WHEN** a frente já terminou e o sandbox foi removido
- **THEN** o chat de cada agente continua disponível a partir da transcrição gravada na pasta da execução

#### Scenario: Frente encerrada antes da transcrição
- **WHEN** a frente terminou sem transcrição gravada, mas a pasta da execução tem o registro de eventos
- **THEN** o chat é reconstruído a partir do registro de eventos

### Requirement: Relatório e diff
A visão de uma frente SHALL mostrar o relatório da frente, quando existir, e o diff da branch da frente em relação ao ponto de partida do repositório-alvo, separado por arquivo. Um diff maior que o limite configurado MUST ser truncado, com aviso.

#### Scenario: Frente pronta para integrar
- **WHEN** você abre uma frente em "pronta para integrar"
- **THEN** a interface mostra o relatório e o diff da branch, arquivo por arquivo
