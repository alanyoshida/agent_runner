# product-agent Specification

## Purpose

Representa o negócio dentro de uma frente. Responde às dúvidas do Dev e confere a change proposta, sempre a partir do item de roadmap, do resumo de decisões e das decisões humanas já tomadas na frente, para que o humano só seja chamado quando essas fontes não bastam.

## Requirements

### Requirement: Fontes do Agente de Produto
O Agente de Produto SHALL usar como fontes somente três coisas:
- o item de roadmap;
- o resumo de decisões;
- as decisões humanas já tomadas na frente (respostas a perguntas escaladas e orientações de ajuste das specs).

Os artefatos da change proposta, quando presentes, MUST ser usados apenas como objeto da análise. Respostas dadas pelo próprio Agente de Produto MUST NOT virar fonte.

#### Scenario: Fonte fora das permitidas
- **WHEN** a resposta a uma pergunta só poderia vir de conhecimento que não está no item, no resumo nem nas decisões humanas da frente
- **THEN** o Agente de Produto escala a pergunta em vez de responder

#### Scenario: Decisão humana tomada na frente
- **WHEN** você respondeu a uma pergunta escalada e a change proposta segue essa resposta
- **THEN** a pré-revisão não aponta esse comportamento como "decisão sem fonte"

#### Scenario: Pergunta repetida pelo Dev
- **WHEN** o Dev pergunta de novo algo que você já respondeu na frente
- **THEN** o Agente de Produto responde citando a sua resposta anterior, sem escalar

### Requirement: Resposta com citação da fonte
Para cada pergunta do Dev, o Agente de Produto SHALL responder ou escalar. Uma resposta MUST citar um trecho literal de uma das fontes (item, resumo de decisões ou decisões humanas da frente) que a sustente. Uma resposta cuja citação não seja encontrada nas fontes MUST ser tratada como escalada.

#### Scenario: Resposta sustentada pelo resumo
- **WHEN** o resumo de decisões diz "a cobrança é mensal" e o Dev pergunta "mensal ou anual?"
- **THEN** a resposta é "mensal"
- **AND** a fonte registrada é o trecho do resumo

#### Scenario: Citação inexistente
- **WHEN** o Agente de Produto responde citando um trecho que não existe em nenhuma das fontes
- **THEN** a pergunta é escalada para o humano
- **AND** o registro indica que a citação não foi encontrada

### Requirement: Escalada com contexto
Uma pergunta escalada SHALL chegar ao humano com:
- a pergunta original do Dev e as opções oferecidas por ele;
- a recomendação do Dev, se houver;
- o motivo da escalada dado pelo Agente de Produto.

Perguntas feitas juntas pelo Dev MUST ser apresentadas juntas. As respondidas pelo Agente de Produto aparecem como já respondidas.

#### Scenario: Lote com perguntas respondidas e escaladas
- **WHEN** o Dev faz três perguntas juntas e o Agente de Produto responde duas
- **THEN** uma única interrupção mostra as três perguntas, duas já com resposta e fonte e uma pendente
- **AND** depois da sua resposta, as três respostas são entregues à sessão do Dev de uma vez

### Requirement: Pré-revisão da change
Depois de cada propose conferido, o Agente de Produto SHALL comparar os artefatos da change com as fontes (item, resumo de decisões e decisões humanas da frente), sem depender de seções de suposições escritas pelo Dev. O resultado MUST ser:
- um veredito, "alinhada" ou "divergente";
- uma lista de divergências, cada uma com tipo, trecho da change e referência à fonte.

Os tipos de divergência são: fora do escopo, item não coberto, decisão sem fonte e contradição com o resumo.

#### Scenario: Requisito fora do escopo
- **WHEN** a change acrescenta um requisito que o item e o resumo não pedem
- **THEN** a pré-revisão é "divergente"
- **AND** lista uma divergência "fora do escopo" com o requisito

#### Scenario: Decisão silenciosa do Dev
- **WHEN** o Dev escolheu um comportamento sobre o qual as fontes não dizem nada, e não marcou isso como suposição
- **THEN** a pré-revisão lista uma divergência "decisão sem fonte" com o trecho da change

### Requirement: Pré-revisão não decide
A pré-revisão SHALL apenas informar. Ela MUST NOT aprovar nem rejeitar a change. Seu relatório MUST acompanhar o pedido de aprovação humana das specs.

#### Scenario: Pré-revisão divergente
- **WHEN** a pré-revisão é "divergente"
- **THEN** a frente pede a aprovação humana do mesmo jeito, com o relatório anexo

### Requirement: Falha do Agente de Produto
Se o Agente de Produto não conseguir produzir uma resposta válida, por erro do modelo, resposta fora do formato ou orçamento esgotado, o sistema SHALL agir de forma conservadora:
- uma pergunta sem resposta válida MUST ser escalada;
- uma pré-revisão sem resultado válido MUST ser registrada como "indisponível", com a causa.

A frente MUST NOT parar por isso.

#### Scenario: Resposta fora do formato
- **WHEN** o modelo do Agente de Produto devolve texto que não segue o formato esperado
- **THEN** as perguntas do lote são escaladas para o humano com o motivo "Agente de Produto indisponível"

#### Scenario: Tempo esgotado na primeira tentativa
- **WHEN** a primeira chamada da pré-revisão esgota o tempo e a segunda devolve um resultado válido
- **THEN** a pré-revisão usa o resultado da segunda chamada

### Requirement: Custo limitado por chamada
Cada chamada do Agente de Produto ao modelo SHALL ter um teto configurável de tokens de saída e SHALL controlar o raciocínio do modelo quando o provedor permitir. Uma resposta cortada no teto MUST ser tratada como resposta inválida, com uma nova tentativa, e não pode aumentar o gasto além de duas chamadas no teto.

#### Scenario: Modelo entra em laço de raciocínio
- **WHEN** o modelo gera tokens sem parar numa pré-revisão
- **THEN** a chamada é cortada no teto de tokens de saída
- **AND** depois de uma nova tentativa também cortada, a pré-revisão fica "indisponível" com a causa "resposta cortada"
