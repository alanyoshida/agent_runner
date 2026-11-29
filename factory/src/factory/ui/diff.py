"""Diff da branch da frente em relação ao ponto de partida do alvo (design D8), calculado no clone."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from factory.gitops import git

DEFAULT_LIMIT = 400_000


def branch_diff(workspace: Path, branch: str, *, limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    if not (workspace / ".git").exists():
        return {"disponivel": False, "motivo": "o clone da frente não existe", "arquivos": [], "truncado": False}
    base = git(workspace, "merge-base", branch, "origin/HEAD")
    if base.returncode != 0:
        return {"disponivel": False, "motivo": "ponto de partida não encontrado no clone", "arquivos": [], "truncado": False}
    start = base.stdout.strip()
    numstat = git(workspace, "diff", "--numstat", f"{start}..{branch}").stdout.splitlines()
    files: list[dict[str, Any]] = []
    total = 0
    truncated = False
    for line in numstat:
        added, removed, path = line.split("\t", 2)
        entry: dict[str, Any] = {"arquivo": path, "adicionadas": None if added == "-" else int(added),
                                 "removidas": None if removed == "-" else int(removed)}
        if truncated:
            entry["patch"] = None
        else:
            patch = git(workspace, "diff", f"{start}..{branch}", "--", path).stdout
            if total + len(patch) > limit:
                truncated = True
                entry["patch"] = None
            else:
                total += len(patch)
                entry["patch"] = patch
        files.append(entry)
    return {"disponivel": True, "base": start[:12], "branch": branch, "arquivos": files, "truncado": truncated}
