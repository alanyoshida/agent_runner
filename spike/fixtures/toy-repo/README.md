# todo

CLI simples de lista de tarefas. As tarefas ficam num arquivo JSON.

```bash
python -m todo add "comprar pão"
python -m todo list
```

O arquivo padrão é `todo.json` no diretório atual; use `--file` ou a variável `TODO_FILE` para mudar.

## Testes

```bash
python -m pytest
```
