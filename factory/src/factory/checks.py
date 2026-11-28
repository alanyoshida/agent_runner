"""Conferências por artefatos, executadas no workspace e fora da sessão do agente.

O agente não decide se a etapa terminou: estas funções olham o que o OpenSpec e os testes dizem.
Adaptado do spike. Diferenças: a change do Dev é a change ativa **nova** em relação ao início da frente
(o alvo pode já ter changes ativas), e o comando de testes e as correções triviais vêm do `.factory.toml`
do repositório-alvo.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from factory.session import CheckResult

# Executa um comando no workspace (no sandbox: `docker exec`; nos testes: subprocess local).
Executor = Callable[..., subprocess.CompletedProcess]

DEFAULT_TEST_CMD = ("python", "-m", "pytest", "-q")
REPO_CONFIG = ".factory.toml"


@dataclass(frozen=True)
class RepoConfig:
    """Configuração da fábrica no repositório-alvo (`.factory.toml`, opcional).

        [checks]
        test = "python -m pytest -q"

        [review]
        trivial_fixes = ["ruff format ."]
    """

    test_cmd: tuple[str, ...] = DEFAULT_TEST_CMD
    trivial_fixes: tuple[str, ...] = ()


class RepoConfigError(ValueError):
    pass


def load_repo_config(workspace: Path) -> RepoConfig:
    path = workspace / REPO_CONFIG
    if not path.exists():
        return RepoConfig()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise RepoConfigError(f"{REPO_CONFIG} inválido: {exc}") from exc
    test = (data.get("checks") or {}).get("test")
    fixes = (data.get("review") or {}).get("trivial_fixes") or []
    if not isinstance(fixes, list) or not all(isinstance(f, str) for f in fixes):
        raise RepoConfigError(f"{REPO_CONFIG}: review.trivial_fixes precisa ser uma lista de comandos")
    return RepoConfig(test_cmd=tuple(shlex.split(test)) if test else DEFAULT_TEST_CMD, trivial_fixes=tuple(fixes))


def _json(proc: subprocess.CompletedProcess) -> dict | None:
    try:
        return json.loads(proc.stdout)
    except (json.JSONDecodeError, TypeError):
        return None


def active_changes(run: Executor) -> list[str]:
    data = _json(run("openspec", "list", "--json")) or {}
    return [c.get("name") for c in data.get("changes", []) if c.get("name")]


@dataclass
class ChangeLocator:
    """Descobre a change criada pelo Dev: a única change ativa que não existia no início da frente.

    Depois de encontrada (`found`), a frente passa o nome adiante e as conferências usam só ele.
    """

    run: Executor
    baseline: list[str] = field(default_factory=list)
    found: str | None = None

    def __call__(self) -> tuple[str | None, str]:
        names = active_changes(self.run)
        if self.found:
            return (self.found, "") if self.found in names else (None, f"a change {self.found} não está mais ativa")
        new = [n for n in names if n not in self.baseline]
        if len(new) == 1:
            self.found = new[0]
            return self.found, ""
        if not new:
            return None, "nenhuma change nova no workspace"
        return None, f"mais de uma change nova: {', '.join(new)}"


def propose_check(run: Executor, locator: ChangeLocator) -> Callable[[], CheckResult]:
    """Concluída só quando todos os artefatos de planejamento existem e a change é válida."""

    def check() -> CheckResult:
        name, problem = locator()
        if not name:
            return CheckResult(False, problem)
        status = _json(run("openspec", "status", "--change", name, "--json"))
        if status is None:
            return CheckResult(False, f"openspec status falhou para {name}")
        missing = [a["id"] for a in status.get("artifacts", []) if a.get("status") not in ("done", "skipped")]
        if missing or not status.get("isPlanningComplete"):
            return CheckResult(False, f"artefatos de planejamento ausentes em {name}: {', '.join(missing) or '?'}")
        validate = run("openspec", "validate", name)
        if validate.returncode != 0:
            out = (validate.stdout + validate.stderr).strip()
            return CheckResult(False, f"openspec validate falhou para {name}: {out[-600:]}")
        return CheckResult(True, f"change {name}: artefatos completos e válida")

    return check


def task_progress(run: Executor, name: str) -> tuple[int, int] | None:
    data = _json(run("openspec", "instructions", "apply", "--change", name, "--json"))
    if not data or "progress" not in data:
        return None
    prog = data["progress"]
    return int(prog.get("complete", 0)), int(prog.get("total", 0))


@dataclass
class ApplyCheckLog:
    last_test_output: str = ""


def apply_check(
    run: Executor,
    locator: ChangeLocator,
    *,
    test_cmd: tuple[str, ...] = DEFAULT_TEST_CMD,
    log: ApplyCheckLog | None = None,
) -> Callable[[], CheckResult]:
    """Concluída só quando todas as tarefas estão marcadas e a suíte de testes passa."""
    log = log if log is not None else ApplyCheckLog()

    def check() -> CheckResult:
        name, problem = locator()
        if not name:
            return CheckResult(False, problem)
        progress = task_progress(run, name)
        if progress is None:
            return CheckResult(False, f"não consegui ler o progresso das tarefas de {name}")
        done, total = progress
        if total == 0 or done < total:
            return CheckResult(False, f"tarefas de {name}: {done}/{total} feitas")
        tests = run(*test_cmd)
        log.last_test_output = (tests.stdout + tests.stderr).strip()[-4000:]
        if tests.returncode != 0:
            return CheckResult(False, f"testes falhando ({done}/{total} tarefas feitas):\n{log.last_test_output[-1500:]}")
        return CheckResult(True, f"tarefas {done}/{total} e testes passando")

    return check
