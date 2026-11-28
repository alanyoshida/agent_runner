import json

import pytest

from todo.cli import main


@pytest.fixture
def todo_file(tmp_path):
    return tmp_path / "todo.json"


def run(todo_file, *args):
    return main(["--file", str(todo_file), *args])


def test_add_creates_task(todo_file, capsys):
    assert run(todo_file, "add", "comprar pão") == 0
    assert "adicionada: 1" in capsys.readouterr().out
    data = json.loads(todo_file.read_text(encoding="utf-8"))
    assert data == [{"id": 1, "text": "comprar pão", "done": False}]


def test_add_increments_id(todo_file):
    run(todo_file, "add", "a")
    run(todo_file, "add", "b")
    data = json.loads(todo_file.read_text(encoding="utf-8"))
    assert [t["id"] for t in data] == [1, 2]


def test_add_rejects_empty_text(todo_file, capsys):
    assert run(todo_file, "add", "   ") == 2
    assert "não pode ser vazio" in capsys.readouterr().err
    assert not todo_file.exists()


def test_list_empty(todo_file, capsys):
    assert run(todo_file, "list") == 0
    assert capsys.readouterr().out.strip() == "nenhuma tarefa"


def test_list_shows_tasks(todo_file, capsys):
    run(todo_file, "add", "a")
    run(todo_file, "add", "b")
    capsys.readouterr()
    assert run(todo_file, "list") == 0
    assert capsys.readouterr().out.splitlines() == ["[ ] 1 a", "[ ] 2 b"]
