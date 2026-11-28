# Resumo de decisões

Decisões tomadas no explore com a pessoa responsável pelo produto, para o CLI `todo`.

- A prioridade tem três níveis: `alta`, `media` e `baixa`.
- Uma tarefa criada sem prioridade fica com prioridade `media`.
- A prioridade é informada na criação, com a opção `--prioridade <nivel>` do comando `add`.
- O comando `list` mostra a prioridade de cada tarefa entre colchetes antes do texto, por exemplo `[alta]`.
- A ordem da lista continua sendo a ordem de criação; ordenar por prioridade fica para depois.
- Um nível de prioridade inválido faz o comando falhar com mensagem de erro, sem criar a tarefa.
