# operator-panel Specification

## Purpose
Dá ao operador uma tela para acompanhar e conduzir as frentes pelo navegador: ver as execuções, encontrar o que espera uma decisão, acompanhar o grafo em andamento e responder às interrupções, sem que nenhum dado saia para serviços de terceiros.

## Requirements

### Requirement: Lista de execuções
O painel SHALL listar as frentes com o título do item, a situação (em andamento, aguardando decisão, encerrada com o estado final), a etapa atual, o gasto até o momento e quando começou. A lista MUST refletir uma mudança de situação sem recarregar a página.

#### Scenario: Frente passa a aguardar decisão
- **WHEN** uma frente em andamento chega à aprovação das specs com a lista aberta
- **THEN** a linha dela passa a mostrar "aguardando decisão" sem recarregar a página

#### Scenario: Frente encerrada
- **WHEN** uma frente termina em "abandonada"
- **THEN** a linha dela mostra esse estado final

### Requirement: Iniciar uma frente pelo painel
O painel SHALL permitir iniciar uma frente informando o item, o resumo de decisões e um repositório escolhido entre os cadastrados. Uma recusa do servidor MUST aparecer com o motivo.

#### Scenario: Início pelo painel
- **WHEN** o operador preenche o item, escolhe um repositório cadastrado e confirma
- **THEN** a frente aparece na lista como em andamento
- **AND** o painel abre a tela dessa execução

#### Scenario: Limite de frentes atingido
- **WHEN** o servidor recusa o início porque o limite de frentes ativas foi atingido
- **THEN** o painel mostra a contagem e o limite informados pelo servidor

### Requirement: Caixa de pendências
O painel SHALL reunir num só lugar as decisões pendentes de todas as frentes, com o tipo da decisão, a frente e há quanto tempo espera. Escolher uma pendência MUST levar à tela da execução com o formulário dela aberto.

#### Scenario: Duas frentes em pausa
- **WHEN** duas frentes aguardam decisão
- **THEN** a caixa mostra duas pendências, cada uma com a frente e o tipo

#### Scenario: Pendência respondida por outra pessoa
- **WHEN** outro operador responde a uma pendência enquanto a caixa está aberta
- **THEN** a pendência sai da caixa sem recarregar a página

### Requirement: Desenho do grafo com o estado dos nós
A tela da execução SHALL mostrar o desenho do grafo servido, com cada nó marcado como não iniciado, em andamento, concluído, com falha ou aguardando decisão. O nó em andamento MUST ficar identificável sem interação.

#### Scenario: Apply em andamento
- **WHEN** o Dev executa o apply
- **THEN** o nó de acompanhamento do Dev aparece em andamento
- **AND** os nós já percorridos aparecem concluídos

#### Scenario: Pausa na aprovação
- **WHEN** a frente para na aprovação das specs
- **THEN** o nó da aprovação aparece aguardando decisão

### Requirement: Progresso ao vivo
Enquanto uma etapa do agente está em andamento, a tela da execução SHALL mostrar as mensagens do agente, as ferramentas chamadas e a contagem de tokens à medida que chegam, além do gasto da frente.

#### Scenario: Ferramenta chamada
- **WHEN** o agente chama uma ferramenta durante a etapa
- **THEN** o nome da ferramenta aparece no progresso da etapa em poucos segundos

### Requirement: Reabrir uma execução
Ao abrir a tela de uma execução já iniciada, o painel SHALL reconstruir o estado dos nós e o progresso a partir dos eventos guardados. Depois de uma queda de conexão, ele MUST continuar do último evento recebido, sem repetir nem perder eventos.

#### Scenario: Abrir no meio de uma etapa
- **WHEN** o operador abre a tela de uma frente cujo apply começou há dez minutos
- **THEN** a tela mostra os nós já concluídos e o progresso do apply desde o começo

#### Scenario: Conexão cai e volta
- **WHEN** a conexão do navegador cai por alguns segundos durante uma etapa
- **THEN** o progresso continua do ponto em que parou, sem itens duplicados

### Requirement: Formulário da decisão pendente
Para uma interrupção pendente, o painel SHALL mostrar o contexto dela e um formulário montado a partir das ações e dos campos que a interrupção descreve. O operador MUST NOT precisar escrever a resposta em formato de dados.

#### Scenario: Aprovação das specs
- **WHEN** a frente aguarda a aprovação das specs
- **THEN** o painel mostra a proposal, as specs e as divergências da pré-revisão
- **AND** oferece "aprovar", "ajustar" com um campo de orientação obrigatório e "rejeitar"

#### Scenario: Pergunta escalada
- **WHEN** a frente aguarda a resposta de uma pergunta escalada
- **THEN** o painel mostra as perguntas já respondidas pelo Agente de Produto, com a fonte
- **AND** oferece, para cada pergunta escalada, as opções do agente e o texto livre quando ela aceita

#### Scenario: Resposta recusada
- **WHEN** a resposta enviada é recusada pela frente
- **THEN** o painel mostra o motivo da recusa
- **AND** mantém o formulário aberto com o que foi preenchido

### Requirement: Interromper uma etapa pelo painel
A tela da execução SHALL oferecer a interrupção da etapa do agente enquanto ela está em andamento, com um pedido de confirmação. Fora de uma etapa do agente, a opção MUST ficar indisponível.

#### Scenario: Interromper o apply
- **WHEN** o operador confirma a interrupção durante o apply
- **THEN** a etapa para
- **AND** a tela passa a mostrar a decisão de falha de etapa, com a causa "interrompida pelo operador"

### Requirement: Relatório da frente encerrada
Para uma frente encerrada, a tela da execução SHALL mostrar o relatório dela, com o estado final, as etapas, as decisões humanas com autor e o gasto por papel.

#### Scenario: Frente pronta para integrar
- **WHEN** o operador abre uma frente que terminou em "pronta para integrar"
- **THEN** a tela mostra o relatório, com o nome da branch entregue

### Requirement: Nenhum recurso de terceiros
O painel MUST NOT carregar scripts, fontes, estilos ou imagens de outra origem, nem enviar dados a outra origem. O servidor SHALL enviar com o painel uma política de segurança de conteúdo que só permite a própria origem.

#### Scenario: Requisições do painel
- **WHEN** o operador navega pelas três telas com uma frente em andamento
- **THEN** todas as requisições do navegador vão para a origem do servidor

#### Scenario: Política enviada
- **WHEN** o navegador pede a página do painel
- **THEN** a resposta traz uma política de segurança de conteúdo restrita à própria origem

### Requirement: Servidor sem o painel construído
Quando os arquivos do painel não existirem, o servidor SHALL subir normalmente, e a página inicial MUST informar como construir o painel. A API MUST funcionar sem o painel.

#### Scenario: Painel não construído
- **WHEN** o servidor é iniciado sem os arquivos do painel e um operador autenticado abre a página inicial
- **THEN** a página explica como construir o painel
- **AND** um comando enviado pela API é atendido normalmente
