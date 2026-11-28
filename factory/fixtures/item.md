---
id: item-1
title: Marcar tarefa como concluída
capabilities: todo-cli
---

Hoje o CLI `todo` só adiciona e lista tarefas, e não há como registrar que uma tarefa foi feita.

Adicionar o comando `done <id>`, que marca a tarefa com aquele id como concluída. Depois disso, `list` mostra a tarefa como `[x]`.

- Se o id não existir, o comando falha com uma mensagem de erro e não altera o arquivo.
- Marcar de novo uma tarefa já concluída não é erro e não muda nada.
