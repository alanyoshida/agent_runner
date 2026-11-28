"""Conferências por artefatos, executadas no workspace e fora da sessão do agente.

O agente não decide se a etapa terminou: estas funções olham o que o OpenSpec e os testes dizem.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from typing import Callable

from orcspike.session import CheckResult

# Executa um comando no workspace (no sandbox: `docker exec`; nos testes: subprocess local).
Executor = Callable[..., subprocess.CompletedProcess]

DEFAULT_TEST_CMD = ("python", "-m", "pytest", "-q")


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
    """Descobre a change criada pelo agente: a única change ativa no workspace."""

    run: Executor
    expected: str | None = None
    found: str | None = None

    def __call__(self) -> tuple[str | None, str]:
        names = active_changes(self.run)
        if self.expected and self.expected in names:
            self.found = self.expected
            return self.found, ""
        if len(names) == 1:
            self.found = names[0]
            return self.found, ""
        if not names:
            return None, "nenhuma change ativa no workspace"
        return None, f"mais de uma change ativa: {', '.join(names)}"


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
