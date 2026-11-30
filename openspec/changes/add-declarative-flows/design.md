# Design

## Context

A motivação está em `proposal.md`, e o comportamento esperado nas specs desta change. O ponto de partida é a v1 (`add-run-server-and-panel`) somada à interface local (`add-local-ui`). Isto é o que já existe e que este desenho reaproveita:

- **Servidor (`factory/src/factory/server/`).**
  - Executa grafos LangGraph registrados como `Agent` em `server/agents.py`, uma estrutura com entrada, resumo, estado final, relatório e `step_nodes`.
  - O `Executor` recebe um `dict[str, Agent]` fixo, montado na subida. Hoje há um só, a `frente`.
  - O grafo roda com `stream(stream_mode=["tasks", "custom", "values"], durability="sync")` e checkpoint no Postgres do servidor. O esquema do banco fica em `server/sql/`.
- **Frente (`factory/src/factory/graph/`).**
  - A topologia está escrita em código (`build.py`).
  - Cada etapa de agente é dividida em `preparar`, `enviar` e `acompanhar`. O envio tem chave única, e o driver não reenvia um texto cuja chave já está na sessão. A etapa só termina por conferência de artefato.
  - A parada de etapa passa pelo registro `factory.stops`, por thread.
- **Sandbox (`factory/src/factory/sandbox.py`).**
  - O container `orcfactory-agent:0.1` roda `opencode serve` e fica na rede `orcfactory-net`. Essa rede é um bridge comum (`internal=false`) e, portanto, tem saída para a LAN e para a internet.
  - O `opencode.json` da imagem tem dois providers fixos (`litellm-dev` e `litellm-review`), cada um com a sua chave virtual em variável de ambiente.
- **Painel (`factory/panel/`).**
  - O desenho do grafo vem de `structure()`, e o formulário de decisão é montado a partir de `acoes`. Essas duas partes já são genéricas.
  - O `StartForm` (item e repositório) e a `RunList` (`titulo`, `repositorio`) são específicos da frente.

## Goals / Non-Goals

**Goals:**
- Executar um `FlowTemplate` sem código novo no servidor, com as garantias de retomada, parada e autoria da v1.
- Manter um grafo LangGraph por versão de template, para que um Run em andamento nunca mude de topologia.
- Impor o escopo de rede de forma que nem `bash` nem `NET_RAW` no sandbox o contornem.
- Deixar o formato pronto para o canvas da change seguinte: um `dag` com dependências, posições num campo à parte e um JSON Schema do documento publicado.

**Non-Goals:**
- Servir fluxos declarados pelo `langgraph dev` e pelo `factory ui`. Eles continuam servindo só a frente.
- Reescrever a frente no formato declarado.
- IPv6 no escopo de rede.
- Editor de YAML com realce de sintaxe ou autocompletar. O painel usa uma área de texto com validação no servidor.

## Decisions

### D1. Onde o código mora

O código novo fica num pacote novo, `factory/src/factory/flows/`:
- `model.py`: os documentos e a validação;
- `expr.py`: as expressões;
- `compile.py`: o template vira um `StateGraph`;
- `tasks.py`: os nós genéricos;
- `catalog.py`: a guarda no banco;
- `egress.py`: a saída controlada.

A frente continua em `factory/graph/` e não depende do pacote novo. O nome do pacote Python continua `factory`, para não mexer na instalação. Já o `apiVersion` dos documentos é `orcstrator/v1alpha1`, porque o formato é do orquestrador, não da fábrica.

*Alternativa:* generalizar `factory/graph/nodes.py` para servir os dois. Foi descartada porque os nós da frente carregam regras do OpenSpec (conferência de change, pré-revisão, commits) que não têm lugar num fluxo genérico.

### D2. Documentos validados por modelos tipados

`FlowTemplate` e `Agent` são modelos Pydantic, e as tarefas formam uma união discriminada pela chave do tipo (`agent`, `gate`, `forEach`, `repeatUntil` e `aggregate`). O YAML é lido com `yaml.safe_load`. A validação tem duas camadas:
1. a estrutura, pelo Pydantic, que traz o caminho do campo em cada erro;
2. as regras do grafo: nomes únicos, dependências existentes, ausência de ciclos, expressões que só apontam para tarefas anteriores, `egress` de tipo `cidr` e agentes cadastrados.

Os erros das duas camadas são juntados numa lista só, como pede a spec. O JSON Schema dos documentos é gerado a partir dos modelos e servido pela API, para o canvas e para editores externos.

*Alternativa:* escrever o JSON Schema à mão e validar só com ele. Foi descartada porque as regras do grafo, como ciclos e referências, não cabem num JSON Schema, e teríamos dois validadores para manter em acordo.

### D3. Expressões mínimas, sem linguagem embutida

As expressões têm a forma `{{ ... }}` e aceitam só caminhos:
- `workflow.parameters.<nome>`;
- `tasks.<tarefa>.outputs[.<caminho>]`;
- `<variável do forEach>[.<caminho>]`;
- `loop.iteration`, a volta atual (começando em 1), só dentro de um `repeatUntil`. É ela que separa os arquivos de saída de cada volta, como `rounds/{{ loop.iteration }}/consolidated.json`;
- `tasks.<portão>.action` e `tasks.<portão>.fields.<campo>`.

Num texto, um valor que não é texto é renderizado como JSON. A condição do `repeatUntil` é um caminho que precisa resolver para booleano, com `not` opcional na frente.

*Alternativas:* Jinja2 em modo sandbox, CEL ou `expr-lang`. Foram descartadas porque são poderosas demais para validar estaticamente, e o canvas precisa saber de quem cada expressão depende. Uma linguagem maior pode entrar depois sem quebrar os caminhos.

### D4. Um grafo compilado por versão de template

`compile(template@versão, agentes@versões)` gera um `StateGraph` que é guardado em cache pela chave `(nome, versão)`. O estado de um Run é genérico:
- `parameters`;
- `outputs`, um dicionário por tarefa; num `forEach`, um dicionário por índice do item, com redutor de mesclagem;
- `gates`, com a ação e os campos de cada portão;
- `iteration`, a volta de cada `repeatUntil`;
- `branches`, a situação de cada ramo;
- `historico`, com o mesmo formato da frente, para as decisões e a autoria;
- `falha` e `estado_final`.

Cada tarefa vira nós no grafo:
- **`agent`:** `<t>.preparar`, `<t>.enviar` e `<t>.acompanhar`, como na frente. O `acompanhar` entra nos `step_nodes`, para a parada de etapa.
- **`gate`:** um nó com `interrupt()`, cujo conteúdo traz `acoes` no formato que o painel já entende (D11 da v1). Cada ação declara o seu efeito:
  - `continue` segue o fluxo;
  - `rerun: <tarefa>` volta a uma tarefa anterior, que recebe os campos da ação como orientação, e depois passa de novo pelo portão;
  - `reject` encerra o Run em "rejeitada".

  A validação recusa um `rerun` que aponte para uma tarefa que não vem antes do portão.
- **`forEach`:** um nó que distribui os itens com `Send`, um nó de ramo (D5) e um nó de junção.
- **`repeatUntil`:** uma aresta condicional, ao fim do bloco, que volta ao começo dele ou segue em frente.
- **`aggregate`:** uma tarefa `agent` cuja entrada são as saídas da origem.

Também entram os nós comuns `provisionar` e `encerrar`, e um `falha_tarefa` que faz a decisão de falha.

O registro de agentes do servidor deixa de ser um `dict` fixo. Passa a ser um provedor que resolve `frente` em código e qualquer outro `agent_id` pelo catálogo. A thread grava o template e a versão na criação, e o `Executor` busca o grafo dessa versão a cada execução, inclusive na retomada ao subir.

*Alternativa:* um interpretador único que lê o template a cada passo, sem compilar. Foi descartada porque perderia o desenho do grafo, as arestas condicionais e a retomada nativa do LangGraph, que são exatamente o que a v1 já prova.

### D5. forEach com `Send`, ramo num nó só, paralelismo por semáforo no ramo

Cada ramo é **um nó só**, que faz a sequência inteira:
1. reencontra ou cria a sessão do ramo;
2. envia o texto com a chave `<run>:<tarefa>:<volta>:<índice>:<tentativa>`;
3. acompanha a sessão;
4. confere a saída;
5. retoma a sessão com o erro de validação, até o limite.

O identificador da sessão do ramo é gravado em `runs/<id>/branches/<tarefa>/<volta>-<índice>.json` assim que a sessão é criada. Isso permite, depois de um reinício, que o nó refeito encontre a mesma sessão. O driver não reenvia um texto cuja chave já está na sessão. O ramo nunca levanta exceção nem interrompe: ele devolve um resultado (`concluido`, `falhou` com a causa, ou `interrompido`). A junção é quem pede uma única decisão humana, quando algum ramo não concluiu (`retry-failed`, `continue-without` ou `abort`).

O paralelismo é limitado por um semáforo do processo, um por `(thread, tarefa, volta)`, que o nó do ramo adquire antes de criar ou retomar a sessão. Todos os ramos entram no superpasso, mas só `parallelism` trabalham ao mesmo tempo. Com `durability="sync"`, o resultado de cada ramo concluído fica gravado como escrita pendente do superpasso, e uma retomada refaz só os ramos que não terminaram.

A sonda 1 (D11) descartou o `max_concurrency` da configuração do `stream`. Ele limita também o executor que grava as escritas pendentes, e a escrita de um ramo concluído ficou na fila atrás dos ramos ativos. Numa queda, esse ramo rodava de novo.

A parada de etapa usa o `factory.stops` da thread. Todos os ramos consultam o mesmo pedido, então todos param.

*Alternativas:*
- **Ramos como subgrafo com `preparar`/`enviar`/`acompanhar`.** Daria um checkpoint por passo do ramo, mas multiplica os nós no desenho e complica a junção. A chave de envio e o arquivo do ramo já garantem a idempotência.
- **Ondas sequenciais de N ramos.** É mais simples, mas um alvo lento seguraria a onda inteira.

### D6. Agentes como agentes do OpenCode, gerados por Run

No provisionamento, o servidor gera um `opencode.json` próprio do Run, a partir das versões congeladas:
- **Um provider por agente** (`litellm-<agente>`), cada um com a sua chave virtual em variável de ambiente. É o mesmo padrão dos providers `litellm-dev` e `litellm-review` de hoje.
- **Uma entrada `agent.<nome>`** com `prompt` (o system prompt), `model` (`litellm-<agente>/<modelo>`), `tools` e `permission` (tudo `allow`, exceto o que o documento negar).

Cada mensagem enviada indica o agente. O arquivo é montado na pasta da execução, fora do workspace do agente, e passado por `OPENCODE_CONFIG`. As chaves só entram por variável de ambiente, nunca no arquivo. **O campo de agente na mensagem e as permissões por agente precisam de sonda** (D11).

*Alternativa:* mandar o system prompt no corpo de cada mensagem. Foi descartada porque as permissões de ferramenta por agente não teriam onde morar, e o histórico da sessão ficaria com o system prompt repetido.

### D7. Saída conferida no host, com formato de escopo

Antes do primeiro envio de cada instância de tarefa (tarefa, volta e item), o arquivo de saída declarado é removido, se existir. Assim, uma saída velha nunca passa na conferência. Numa nova tentativa da mesma instância, o arquivo fica.

A pasta de trabalho do sandbox é montada no host, como na frente. A conferência lê o arquivo declarado no host e valida com `jsonschema`, na versão 2020-12. Arquivos `.md` só precisam existir e não estar vazios. Um erro de validação volta para a mesma sessão com o caminho do campo e a mensagem.

O esquema pode usar o formato próprio `x-in-scope` num endereço ou numa rede. O verificador desse formato é registrado com o CIDR do Run e recusa valores fora dele. É assim que o plano do recon recusa um alvo fora do escopo (spec `network-recon-flow`), antes de qualquer pacote sair.

### D8. Saída controlada: o sandbox atrás de um roteador

```
 rede interna do Run (internal, sem IP do host)    orcfactory-net
 +-----------------------------+                   +-----------------------------------------+
 | netns do sandbox            |  rota padrão      | saída do Run .2 (nftables, NET_ADMIN)    |
 |  (dono: container .3,       | ---------------> |  forward: LiteLLM, CIDR - exclusões      | --> host --> LAN
 |   sem processo do agente)   |  via IP da saída  |  dnat: 127.0.0.1:<porta> -> sandbox:4096 |
 |  sandbox: opencode + nmap   |                   |  dnat: .2:4000 -> LiteLLM; masquerade    |
 |   sem root, sem capacidades |                   +-----------------------------------------+
 +-----------------------------+
```

- **Rede interna por Run.** Ela é criada como `internal`. Nela ficam o dono do netns do sandbox e a saída.
- **Rota padrão.** O dono do netns é um container mínimo, que tem `NET_ADMIN`, define a rota padrão para o IP da saída e fica parado. O sandbox entra com `--network container:<dono>`, sem `NET_ADMIN`, então não consegue trocar a rota nem as regras.
- **Rede interna sem IP do host** (`com.docker.network.bridge.inhibit_ipv4=true`) e com IPs fixos: a saída em `.2` e o dono em `.3` de uma `/28` livre do pool `10.231.0.0/16`, que não cruza redes do Docker, rotas da máquina nem o escopo. Sem isso, o sandbox alcançaria o IP do host no bridge interno direto, sem passar pela saída.
- **API do OpenCode pela saída.** A saída publica a porta em `127.0.0.1` e encaminha para o sandbox (DNAT), aceitando só conexões vindas do gateway da `orcfactory-net`.
- **LiteLLM pela saída.** O sandbox usa `http://<IP da saída>:4000/v1`, e a saída encaminha ao LiteLLM. O endereço do LiteLLM e o do gateway são resolvidos pela própria saída a cada carga das regras (`egress-load`), então uma troca de IP do LiteLLM não quebra um Run em pausa. A carga troca só as tabelas da saída: um `flush ruleset` apagaria as regras do DNS interno que o Docker põe no container.
- **A saída** é um container pequeno com `nftables` e `NET_ADMIN`, ligado a duas redes: a interna e a `orcfactory-net`, que chega ao LiteLLM e tem NAT para fora. As regras de `forward` permitem só três coisas:
  - o LiteLLM;
  - o CIDR do Run, sem as exclusões;
  - o resolvedor de DNS do Docker, para o nome `litellm`.

  Todo o resto é descartado, e o tráfego que sai é mascarado.
- **Exclusões.** São calculadas na subida da saída: os endereços da máquina da fábrica (todas as interfaces do host), `127.0.0.0/8`, as sub-redes das redes do Docker e a própria sub-rede interna.
- **Sem `NET_RAW` e sem root no sandbox.** A sonda 3 (D11) mostrou que o socket de pacote não escapa da rede interna. Mesmo assim, o `nmap -sS` só roda como root dentro do container, porque com usuário comum o `NET_RAW` não tem efeito e o `no-new-privileges` impede capacidade por arquivo. Rodar o agente como root deixaria arquivos do root na pasta da execução. O sandbox continua como o da frente, sem root, com `--cap-drop ALL` e `no-new-privileges`, e o recon usa varredura por conexão (`-sT`), que a sonda confirmou atrás do roteador. O desenho de roteador fica, porque é ele que impede o escape caso algum dia o sandbox ganhe `NET_RAW`.
- **Fluxo sem escopo.** Usa a mesma montagem, com regras que só permitem o LiteLLM.
- **Registro da saída.** Conjuntos dinâmicos guardam os destinos de conexões novas aceitas e bloqueadas. O fim do Run os lê antes de remover a saída, e o relatório os mostra.
- **Redes de laboratório** (`FACTORY_FLOW_LAB_NETWORKS`, vazio por padrão). São redes do Docker que a saída também alcança, fora das exclusões, para testar sem a rede de verdade. Elas são ligadas com prioridade de gateway negativa, para a rota padrão da saída continuar na `orcfactory-net`.
- **Retomada e remoção.** O escopo efetivo, com o CIDR e as exclusões, fica em `runs/<id>/egress.json`. O `attach` recria a rede, o dono e a saída a partir desse arquivo antes de devolver o sandbox. A remoção derruba os três junto com o sandbox, e a limpeza inclui os recursos com o rótulo do Run.

*Alternativas:*
- **Regras na cadeia `DOCKER-USER` do host.** Exigiriam root no host para o servidor.
- **Proxy HTTP/SOCKS.** Não cobre a varredura de portas, e o agente pode ignorá-lo.
- **Restrição só no prompt.** Não impõe nada, porque o agente tem `bash`.

### D9. Catálogo e versões no Postgres do servidor

As tabelas novas entram em `server/sql/002_catalogo.sql`:
- `flow_templates` e `flow_agents`, com nome, versão, documento em `jsonb`, hash do conteúdo, autor e data. A chave é `(nome, versão)`.
- `run_bindings`, que liga a thread ao template e à versão, às versões congeladas dos agentes e aos argumentos resolvidos.

Uma gravação compara o hash com o da versão atual e não cria versão se for igual. As versões congeladas são resolvidas na criação do Run, na mesma transação que grava o `run_binding`. O `network-recon`, os dois agentes, os esquemas e os prompts ficam em `factory/flows/builtin/`. O `factory serve init` cadastra o que não existe e nunca sobrescreve.

*Alternativa:* documentos em arquivos numa pasta, versionados por git. Foi descartada porque o usuário quer gerenciar pelo portal. A exportação e a importação em YAML cobrem o caso do git.

### D10. Painel

- **Início:** o `StartForm` passa a ser gerado. Para a frente, ele mantém os campos de hoje; para um template, mostra um campo por parâmetro, com o tipo. O campo `cidr` mostra a contagem de endereços e as exclusões, pedidas ao servidor.
- **Lista de execuções:** mostra o template e a versão quando a execução não é da frente.
- **Rotas novas:**
  - `#/fluxos`: lista e detalhe, com o desenho pelo `GraphView` de hoje, a partir da estrutura da versão, e o YAML;
  - `#/fluxos/novo`: colar ou importar um YAML;
  - `#/agentes`: formulário e histórico de versões.
- **Desenho de um Run:** usa a estrutura da versão fixada nele. Os ramos de um `forEach` aparecem como contagem no nó ("3 de 4 concluídos"), e não como nós separados.

### D11. Sondas antes da implementação

Como no grupo 1 da v1, os pontos que decidem partes do desenho são medidos primeiro, com registro em `NOTES.md`:
1. **`Send` com limite de paralelismo e `durability="sync"`:** se uma morte do processo no meio de 4 ramos refaz só os que não terminaram, e se o limite é respeitado. *Feita:* o `max_concurrency` falhou, e o semáforo no ramo passou (`NOTES.md`).
2. **OpenCode 1.19.5:** se o campo de agente na mensagem funciona, se o system prompt e as permissões por agente vêm do `opencode.json`, e se um provider por agente funciona.
3. **Saída controlada** (*feita:* tudo bloqueado como esperado, `-sS` exige root, `NOTES.md`):
   - se o `nmap -sS` e o `-sT` passam pelo roteador;
   - se um destino fora do CIDR, a máquina da fábrica e a internet ficam bloqueados;
   - se um socket de pacote com `NET_RAW` consegue escapar;
   - se o sandbox, sem `NET_ADMIN`, falha ao tentar trocar a rota.
4. **`jsonschema` com o formato `x-in-scope`:** se recusa um alvo fora do CIDR e aceita um dentro.

## Risks / Trade-offs

- **[A varredura age na rede real e pode incomodar equipamentos ou disparar alertas.]** → O paralelismo é declarado e começa baixo no recon (2). O prompt do scanner fixa um ritmo conservador (`-T3`), o portão obriga a aprovar o plano, e o relatório registra quem aprovou.
- **[Um CIDR largo, que é livre por decisão do usuário, vira uma varredura grande.]** → A contagem de endereços aparece no formulário e no portão, e o planejador propõe alvos, não a faixa inteira. Mesmo assim, nada impede um `/16` aprovado. Fica registrado como decisão do usuário.
- **[O semáforo só vale dentro de um processo.]** → O servidor já é instância única (trava no banco), então todos os ramos de um Run rodam no mesmo processo.
- **[Varredura só por conexão.]** → O `-sT` é mais lento e mais visível nos registros dos alvos do que o `-sS`. Para um inventário autorizado da própria rede, isso é aceitável, e o ganho é o sandbox continuar sem root.
- **[O cache de grafos cresce com versões antigas.]** → O cache guarda só as versões com Run sem estado final e a versão atual, e as outras são recompiladas sob demanda.
- **[O formato sem linguagem de expressão é limitado.]** → O limite é intencional nesta change. Os caminhos continuam válidos se uma linguagem maior entrar depois.
- **[Um agente com `bash: allow` e o `opencode.json` gerado na pasta da execução.]** → O arquivo fica fora do workspace montado no sandbox e não tem chave. As chaves entram só por variável de ambiente, como hoje.

## Migration Plan

1. O `factory serve init` aplica `002_catalogo.sql` e cadastra o fluxo de exemplo. Em servidores que já existem, ele só acrescenta, e as frentes em andamento não são afetadas.
2. A imagem do recon é construída localmente por um comando do README (`docker build` com `Dockerfile.recon`), assim como a imagem do agente. A imagem da saída controlada é construída do mesmo jeito.
3. Os aliases `recon-planner` e `recon-scanner` entram no `litellm.config.yaml`, com preço. O `factory gateway up` que os aplica no gateway é rodado pelo usuário no checkout principal, como hoje.
4. **Reversão:** as tabelas novas não são lidas pela frente. Voltar o código para a v1 deixa o catálogo parado no banco, sem efeito nas frentes.

## Open Questions

- Quanto tempo guardar as versões antigas de templates e agentes que nenhum Run usa. Por ora, todas ficam, e uma política de retenção pode entrar depois sem mudar o formato.
