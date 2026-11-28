from pathlib import Path

import pytest

from orcspike.item import ItemError, load_item, parse_item

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "item.md"


def test_fixture_item_is_valid():
    item = load_item(FIXTURE)
    assert item.id == "item-1"
    assert item.title == "Marcar tarefa como concluída"
    assert "done <id>" in item.description
    assert item.capabilities == ["todo-cli"]
    assert item.change_name == "marcar-tarefa-como-concluida"


def test_item_without_description_is_refused():
    with pytest.raises(ItemError, match="description"):
        parse_item("---\ntitle: Algo\n---\n\n   \n")


def test_item_without_title_is_refused():
    with pytest.raises(ItemError, match="title"):
        parse_item("---\nid: x\n---\nTem descrição mas não tem título.\n")


def test_unclosed_front_matter_is_refused():
    with pytest.raises(ItemError, match="fechamento"):
        parse_item("---\ntitle: Algo\nsem fechamento\n")
