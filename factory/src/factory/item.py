"""Item de roadmap: a unidade de trabalho que uma frente leva de propose até pronta para integrar.

Formato: front matter simples (linhas `chave: valor` entre `---`) seguido da descrição em Markdown.
Campos obrigatórios: `title` no front matter e uma descrição não vazia no corpo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


class ItemError(ValueError):
    """O item de roadmap é inválido; a mensagem nomeia o campo com problema."""


@dataclass(frozen=True)
class RoadmapItem:
    id: str
    title: str
    description: str
    capabilities: list[str] = field(default_factory=list)

    @property
    def change_name(self) -> str:
        """Nome kebab-case sugerido para a change do OpenSpec."""
        slug = re.sub(r"[^a-z0-9]+", "-", _strip_accents(self.title).lower()).strip("-")
        return slug or self.id


def _strip_accents(text: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def parse_item(text: str, *, default_id: str = "item") -> RoadmapItem:
    meta: dict[str, str] = {}
    body = text
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        try:
            end = next(i for i, line in enumerate(lines[1:], start=1) if line.strip() == "---")
        except StopIteration as exc:
            raise ItemError("front matter sem o '---' de fechamento") from exc
        for line in lines[1:end]:
            if not line.strip():
                continue
            key, sep, value = line.partition(":")
            if not sep:
                raise ItemError(f"linha inválida no front matter: {line!r}")
            meta[key.strip().lower()] = value.strip()
        body = "\n".join(lines[end + 1 :])

    title = meta.get("title", "").strip()
    if not title:
        raise ItemError("campo ausente: title")
    description = body.strip()
    if not description:
        raise ItemError("campo ausente: description (o corpo do item está vazio)")

    caps = [c.strip() for c in meta.get("capabilities", "").split(",") if c.strip()]
    return RoadmapItem(
        id=meta.get("id", "").strip() or default_id,
        title=title,
        description=description,
        capabilities=caps,
    )


def load_item(path: Path) -> RoadmapItem:
    return parse_item(path.read_text(encoding="utf-8"), default_id=path.stem)


def item_text(item: RoadmapItem) -> str:
    """Texto do item usado como fonte pelo Agente de Produto (título + descrição)."""
    return f"{item.title}\n\n{item.description}"
