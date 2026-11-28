"""Interface de linha de comando."""

import argparse
import os
import sys
from pathlib import Path

from todo import store


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="todo", description="Lista de tarefas")
    parser.add_argument(
        "--file",
        default=os.environ.get("TODO_FILE", "todo.json"),
        help="arquivo JSON das tarefas (padrão: todo.json ou $TODO_FILE)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="adiciona uma tarefa")
    add.add_argument("text", help="texto da tarefa")

    sub.add_parser("list", help="lista as tarefas")
    return parser


def format_task(task: store.Task) -> str:
    mark = "x" if task.done else " "
    return f"[{mark}] {task.id} {task.text}"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    path = Path(args.file)
    tasks = store.load(path)

    if args.command == "add":
        text = args.text.strip()
        if not text:
            print("erro: o texto da tarefa não pode ser vazio", file=sys.stderr)
            return 2
        task = store.Task(id=store.next_id(tasks), text=text)
        tasks.append(task)
        store.save(path, tasks)
        print(f"adicionada: {task.id}")
        return 0

    if args.command == "list":
        if not tasks:
            print("nenhuma tarefa")
            return 0
        for task in tasks:
            print(format_task(task))
        return 0

    return 1
