"""Repositórios cadastrados (design D8): o servidor só inicia uma frente sobre um repositório deste arquivo.

`factory/repos.toml` fica fora do git e mapeia nome para caminho:

    [repos]
    toy = "/home/voce/alvos/toy"

O arquivo é relido a cada consulta: cadastrar um repositório não exige reiniciar o servidor.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from factory.server.store import StoreError

NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")


class Repos:
    def __init__(self, path: Path) -> None:
        self.path = path

    def all(self) -> dict[str, Path]:
        if not self.path.exists():
            return {}
        try:
            data = tomllib.loads(self.path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, OSError) as exc:
            raise StoreError(f"{self.path.name} não pôde ser lido: {exc}", "unknown_error") from None
        table = data.get("repos") or {}
        if not isinstance(table, dict):
            raise StoreError(f"{self.path.name}: a seção [repos] precisa mapear nome para caminho", "unknown_error")
        out: dict[str, Path] = {}
        for name, value in table.items():
            if not NAME.match(str(name)) or not isinstance(value, str) or not value.strip():
                raise StoreError(f"{self.path.name}: entrada inválida {name!r} (nome em minúsculas, sem espaço, e um "
                                 "caminho em texto)", "unknown_error")
            out[str(name)] = Path(value).expanduser()
        return out

    def names(self) -> list[str]:
        return sorted(self.all())

    def resolve(self, name: object) -> Path:
        """Caminho do repositório cadastrado com este nome. Um caminho ou um nome desconhecido é recusado."""
        known = self.all()
        if not isinstance(name, str) or not name.strip():
            raise StoreError("informe em `repositorio` o nome de um repositório cadastrado")
        name = name.strip()
        if name not in known:
            listed = ", ".join(sorted(known)) or "nenhum (preencha factory/repos.toml)"
            if not NAME.match(name):
                raise StoreError("`repositorio` aceita só o nome de um repositório cadastrado, não um caminho "
                                 f"(cadastrados: {listed})")
            raise StoreError(f"repositório não cadastrado: {name!r} (cadastrados: {listed})")
        return known[name]
