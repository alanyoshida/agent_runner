# Design

## Context

Este repositório ainda não tem código nem está sob git. Ele vai abrigar a fábrica; o software que a fábrica produz vive em outro repositório (o repositório-alvo), que tem o seu próprio OpenSpec. A motivação do spike está em `proposal.md`.

### Arquitetura-alvo que o spike precisa informar

A exploração fechou o desenho abaixo. O spike não o constrói; ele testa a parte da qual todo o resto depende (marcada com `*`).

```
 [Humano] necessidade de negocio
    |
    v
 Orquestrador (explore, conversa de duas vias) -> roadmap + resumo de decisoes
    |                                              (humano aprova)
    v
 Ondas de ate 2 itens, separadas por capability
    |
    v
 Frente (1 sandbox, 1 change):                                        *
    Dev: propose -> conferencia -> pre-revisao do Agente de Produto   *
         -> humano aprova specs -> apply -> conferencia               *
    Revisor hibrido (max 3 voltas) -> pronto para integrar
    |
    v
 Agregador (merge + testes, sem corrigir; falha volta para a frente)
    |
    v
 Orquestrador: checagem de sobreposicao das deltas -> archive em sequencia -> PR
```

Decisões da exploração que restringem o spike:

- OpenCode roda com todas as permissões liberadas, e isso só é aceitável dentro de um sandbox descartável.
- A chave real do LLM fica em um gateway LiteLLM; o sandbox recebe uma chave virtual com orçamento.
- Um sandbox em pausa (aguardando resposta humana) não é removido; o limite de tempo conta só execução ativa.
- A passagem de etapa é decidida por artefatos, não pelo texto do chat.
- Commit a cada etapa conferida, como seguro contra a perda do sandbox.

### Fatos verificados nesta máquina

- OpenCode 1.19.5 instalado. A descrição da API do `opencode serve` lista: `POST /session`, `POST /session/{id}/command`, `POST /session/{id}/prompt_async`, `POST /session/{id}/abort`, `GET /session/{id}/event`, `GET /event`, `GET /command`, `GET /question`, `POST /question/{id}/reply`, e os eventos `session.idle`, `session.error`, `question.asked` e `permission.asked`.
- `openspec init --tools opencode` existe (OpenSpec 1.15.0).
- Docker 29.10, Docker Compose v5.8, Python 3.14, `uv` 0.13 e git 2.54 estão disponíveis.
- Já há dois processos `opencode serve` na porta 4096; o spike não pode usá-la.

O formato exato dos eventos e do corpo de `command` não foi inspecionado. Por isso a primeira tarefa do driver é gravar um fluxo real de eventos antes de fechar o classificador.

## Goals / Non-Goals

**Goals:**

Responder, com evidência gravada, às perguntas abaixo:

| # | Pergunta |
|---|---|
| Q1 | Os comandos do OpenSpec aparecem em `GET /command` no repositório-alvo e podem ser disparados por `POST /session/{id}/command`? |
| Q2 | Um agente headless leva um item de `propose` a `apply` sem humano? Em quantas de 3 execuções? |
| Q3 | Quando o agente tem uma dúvida, ele usa a ferramenta de pergunta (`question.asked`) ou escreve a pergunta em texto e para? Com que frequência cada caso ocorre? |
| Q4 | A conferência por artefatos distingue corretamente "concluída" de "incompleta"? |
| Q5 | Com as permissões liberadas, algum `permission.asked` ainda é emitido? |
| Q6 | O OpenCode funciona atrás do LiteLLM (chamadas de ferramenta, streaming, cache de prompt)? |
| Q7 | Chave virtual com orçamento: o corte funciona e o gasto por execução é legível? |
| Q8 | Quanto custa e quanto demora cada etapa? |

- Deixar três módulos pequenos (sandbox, driver, execução) cujas interfaces sirvam de rascunho para o v0.

**Non-Goals:**

- LangGraph, checkpointer, `interrupt()`, frentes paralelas, Revisor, Agregador, Agente de Produto, UI e Kubernetes.
- Robustez de produção: o código do spike pode ser reescrito no v0.
- Rede com saída restrita por lista de destinos. O spike usa um repositório de brinquedo, sem credencial de git remoto.
- Medir qualidade do código gerado além de "os testes do repositório-alvo passam".

## Decisions

### D1. Python com `uv`, em um diretório `spike/` isolado

O spike é um pacote Python pequeno (`spike/orcspike/`) com um comando de linha. A fábrica usará LangGraph em Python, então o cliente HTTP e a lógica de classificação podem ser aproveitados ou servir de referência.

- *Alternativa: shell com `curl`.* Mais rápido para o primeiro teste, mas a máquina de estados do driver e o consumo de SSE ficam frágeis.
- *Alternativa: SDK TypeScript do OpenCode.* Tipos prontos, mas em outra linguagem que a do orquestrador.
- *Suposição registrada:* a fábrica será escrita em Python. A conversa de origem usou Python nos exemplos, mas isso não foi decidido explicitamente.

### D2. Compose para a infraestrutura fixa, `docker run` para cada sandbox

LiteLLM e Postgres sobem uma vez por `docker compose` (`spike/docker/compose.yaml`) em uma rede privada. Cada sandbox é criado por execução com `docker run` nessa rede, com a etiqueta `orcspike.run=<run-id>`. Isso reproduz o formato futuro: infraestrutura estável e sandboxes efêmeros criados pelo orquestrador.

- *Alternativa: tudo no compose.* Não exercita a criação e a remoção por execução, que é o que o v0 fará.
- *Alternativa: SDK Python do Docker.* Uma dependência a mais sem ganho para um spike; o CLI por subprocesso basta.

O Postgres é necessário porque as chaves virtuais do LiteLLM exigem banco de dados.

### D3. Imagem do agente com versões fixas

A imagem (`spike/docker/Dockerfile.agent`) contém OpenCode 1.19.5, OpenSpec 1.15.0, git, Python, `uv` e `pytest`. As versões são fixas porque a API verificada é a da 1.19.5. O container roda com `--user $(id -u):$(id -g)`, `--cap-drop ALL`, `--security-opt no-new-privileges` e limites de CPU e memória, com `HOME` em um diretório gravável próprio.

### D4. Diretório de trabalho por bind mount, preparado na entrada do container

Cada execução tem `spike/runs/<run-id>/workspace/`, montado em `/workspace`. O script de entrada copia o repositório de brinquedo, faz `git init` e o commit inicial, roda `openspec init --tools opencode` e só então inicia `opencode serve`. O bind mount deixa o resultado inspecionável no disco depois que o container é removido.

- *Alternativa: volume nomeado e `docker cp`.* Mais parecido com o K8s (`emptyDir`), mas dificulta a inspeção, que é o objetivo do spike.

### D5. OpenCode aponta para o LiteLLM como provedor compatível com OpenAI

O `opencode.json` da imagem define um provedor cujo endereço é o LiteLLM na rede privada, com a chave lida de variável de ambiente e `permission` liberando edição, shell e acesso web. O nome do modelo vem de configuração.

- *Alternativa: rota de passagem nativa do provedor no LiteLLM.* Preserva recursos específicos, como cache de prompt. Fica como plano B se Q6 mostrar problema na rota compatível com OpenAI.

### D6. Chave virtual por execução, sem prazo de validade

Ao provisionar, o spike cria uma chave no LiteLLM com orçamento máximo (padrão US$ 3, configurável) e metadado `run_id`. Ao remover, apaga a chave. Não há prazo de validade por tempo, porque um sandbox em pausa não pode perder a credencial; o limite é o orçamento. O gasto da execução é lido do LiteLLM pela chave.

### D7. Driver como máquina de estados sobre o fluxo de eventos

```
 envia comando --> [executando] --+--> session.idle + conferencia ok ----> concluida
                       ^          +--> question.asked -------------------> pergunta pendente
                       |          +--> session.idle + conferencia falha -> incompleta
                       |          +--> session.error / permission.asked -> erro
                       |          +--> limite de tempo ativo ------------> tempo esgotado (abort)
                       |
                       +---- resposta / instrucao de continuar
```

O driver assina os eventos da sessão antes de enviar o comando, grava cada evento em `events.jsonl` e mantém um relógio de execução ativa que para enquanto há pergunta pendente. A conferência é uma função recebida de quem chama, o que mantém o driver independente do OpenSpec. Limites padrão: 15 minutos ativos para propose, 30 para apply, 2 retomadas.

- *Alternativa: chamada síncrona `POST /session/{id}/message` esperando a resposta.* Mais simples, mas não enxerga perguntas nem permite medir o que acontece durante a etapa.

### D8. Conferências rodam no sandbox, fora da sessão do agente

A conferência de propose executa `openspec status --change <nome> --json` e `openspec validate <nome>` por `docker exec`. A de apply verifica as tarefas (pela saída JSON do OpenSpec, ou pelas caixas de `tasks.md` se o JSON não trouxer a contagem) e roda `pytest`. Nada disso passa pelo agente, para que ele não possa declarar sucesso por conta própria.

### D9. Repositório-alvo de brinquedo e item fixo

`spike/fixtures/toy-repo/` é um CLI de lista de tarefas em Python com os comandos `add` e `list` e testes em `pytest`. O item de teste (`spike/fixtures/item.md`) pede o comando `done`, que marca uma tarefa como concluída. É pequeno o bastante para custar pouco e real o bastante para exigir spec, código e teste.

### D10. Instrução fixa para o modo headless

Os argumentos de cada comando levam o item e um preâmbulo fixo: perguntar somente se a dúvida for bloqueante, usar a ferramenta de pergunta quando perguntar, e registrar suposições no `design.md` da change. Isso mede o comportamento com a instrução que a fábrica usaria.

### D11. Servidor OpenCode restrito à máquina local

A porta do servidor é publicada somente em `127.0.0.1`, em uma porta livre escolhida na hora. Se o OpenCode aceitar senha de servidor por variável de ambiente, o spike a define com um valor gerado por execução; a tarefa correspondente confirma isso.

### D12. Achados em um documento, decisão com o usuário

`spike/FINDINGS.md` responde Q1 a Q8, cada resposta apontando para a evidência em `spike/runs/`. O documento apresenta os dados; a decisão de seguir com o desenho é do usuário.

## Risks / Trade-offs

- [Os comandos do OpenSpec podem ser instalados para o OpenCode só como skills, sem aparecer em `GET /command`] → A tarefa de Q1 verifica isso primeiro. Plano B: enviar a instrução como prompt em `prompt_async`, pedindo o uso da skill, e registrar a diferença nos achados.
- [O formato real dos eventos pode diferir do suposto] → O driver começa por uma tarefa que grava um fluxo real; o classificador é escrito contra essa gravação, e os testes usam a gravação como fixture.
- [A rota compatível com OpenAI do LiteLLM pode quebrar chamadas de ferramenta ou o cache de prompt] → É a pergunta Q6. Plano B em D5.
- [O repositório de brinquedo é fácil e pode dar um resultado otimista] → Os achados declaram essa limitação. Um item mais difícil fica como sugestão de próximo passo.
- [Três execuções são uma amostra pequena] → O resumo é tratado como sinal, não como taxa de confiabilidade; o número de execuções é configurável.
- [Gasto de tokens sem controle] → Orçamento por chave virtual (D6) e limites de tempo ativo (D7).
- [Vazamento da chave real por commit acidental] → `.env` fica em `.gitignore` desde a primeira tarefa, e a chave só é lida pelo container do LiteLLM. O repositório ainda não está sob git.
- [Sandboxes sobrando após uma falha do script] → Remoção em bloco `finally` e comando de limpeza por etiqueta.
- [Imagem do LiteLLM comprometida ou alterada] → Versão fixa por tag e digest no compose.

## Open Questions

- Qual provedor e qual modelo usar nas execuções. É um valor de configuração em `.env`; não muda as tarefas.
- Promover o código do spike para o v0 ou reescrevê-lo. Decide-se depois dos achados.
