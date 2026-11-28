"""Operações de git da frente, executadas no host: validação do alvo, commit por etapa, descarte e entrega.

O workspace é um clone do alvo na pasta da execução (montado no sandbox), então o host o manipula
direto, mesmo com o sandbox parado ou perdido.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

GIT_IDENTITY = ("-c", "user.name=orcfactory", "-c", "user.email=factory@orcfactory.invalid")


def git(cwd: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=300)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} falhou: {proc.stderr.strip()[:300]}")
    return proc


def validate_target(repo: Path) -> str | None:
    """Problema que impede o repositório de ser alvo de uma frente, ou None se está tudo certo."""
    repo = Path(repo).expanduser()
    if not repo.is_dir():
        return f"{repo} não existe ou não é um diretório"
    top = git(repo, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        return f"{repo} não é um repositório git"
    if Path(top.stdout.strip()).resolve() != repo.resolve():
        return f"{repo} está dentro do repositório {top.stdout.strip()}; informe a raiz dele"
    if git(repo, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0:
        return f"{repo} não tem nenhum commit"
    proc = subprocess.run(["openspec", "list", "--json"], cwd=repo, capture_output=True, text=True, timeout=60)
    try:
        root = (json.loads(proc.stdout) or {}).get("root") or {}
    except json.JSONDecodeError:
        root = {}
    if not root or Path(root.get("path", "")).resolve() != repo.resolve():
        return f"{repo} não tem uma raiz do OpenSpec: rode `openspec init` nele antes de iniciar a frente"
    return None


def head(ws: Path) -> str:
    return git(ws, "rev-parse", "--short", "HEAD", check=True).stdout.strip()


def is_dirty(ws: Path) -> bool:
    """Há alterações (versionadas ou arquivos novos não ignorados) no workspace?"""
    return bool(git(ws, "status", "--porcelain").stdout.strip())


def commit_step(ws: Path, step: str, change: str | None, note: str = "") -> str | None:
    """Commita tudo o que mudou, com a etapa na mensagem. Sem alteração, não commita e devolve None."""
    git(ws, "add", "-A", check=True)
    if git(ws, "diff", "--cached", "--quiet").returncode == 0:
        return None
    message = f"factory({step}): {change or 'sem change'}"
    if note:
        message += f"\n\n{note}"
    git(ws, *GIT_IDENTITY, "commit", "-q", "-m", message, check=True)
    return head(ws)


def discard_changes(ws: Path) -> list[str]:
    """Volta o workspace ao último commit. Devolve os caminhos descartados (para o registro)."""
    changed = [line[3:] for line in git(ws, "status", "--porcelain").stdout.splitlines() if line.strip()]
    git(ws, "reset", "-q", "--hard", "HEAD", check=True)
    git(ws, "clean", "-q", "-fd", check=True)  # sem -x: arquivos ignorados e excluídos ficam
    return changed


def branch_exists(repo: Path, branch: str) -> bool:
    return git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0


def deliver(repo: Path, ws: Path, branch: str) -> tuple[bool, str]:
    """Traz a branch da frente para o repositório-alvo como branch nova.

    Só acrescenta a ref: a branch atual, a working tree e as outras branches do alvo não mudam.
    Se a branch já existir no alvo, não mexe nela e devolve False.
    """
    if branch_exists(repo, branch):
        return False, f"a branch {branch} já existe em {repo}; a da frente ficou só no clone ({ws})"
    proc = git(repo, "fetch", "-q", "--no-tags", str(ws), f"refs/heads/{branch}:refs/heads/{branch}")
    if proc.returncode != 0:
        return False, f"git fetch da branch falhou: {proc.stderr.strip()[:300]}; ela ficou só no clone ({ws})"
    return True, f"branch {branch} criada em {repo}"
