"""Leitura e gravação das tarefas em um arquivo JSON."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class Task:
    id: int
    text: str
    done: bool = False


def load(path: Path) -> list[Task]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [Task(**item) for item in data]


def save(path: Path, tasks: list[Task]) -> None:
    path.write_text(
        json.dumps([asdict(t) for t in tasks], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def next_id(tasks: list[Task]) -> int:
    return max((t.id for t in tasks), default=0) + 1
