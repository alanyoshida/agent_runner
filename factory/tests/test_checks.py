"""Conferências por artefatos (adaptadas do spike) com workspaces no disco; usa o CLI `openspec` local."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from factory.checks import (
    ApplyCheckLog,
    ChangeLocator,
    RepoConfigError,
    apply_check,
    load_repo_config,
    propose_check,
)

TOY = Path(__file__).resolve().parents[1] / "fixtures" / "toy-repo"
CHANGE = "add-done-command"
TEST_CMD = (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")

pytestmark = pytest.mark.skipif(shutil.which("openspec") is None, reason="CLI openspec não instalado")

PROPOSAL = """# Proposal

## Why

O CLI não registra tarefas concluídas.

## What Changes

- Novo comando `done <id>`.

## Capabilities

### New Capabilities

- `todo-cli`: comandos do CLI de tarefas.

### Modified Capabilities

Nenhuma.

## Impact

`todo/cli.py`.
"""

SPEC = """# Spec Delta

## Purpose

Comandos de linha de comando para gerenciar a lista de tarefas do usuário.

## ADDED Requirements

### Requirement: Marcar tarefa como concluída
O CLI SHALL marcar como concluída a tarefa com o id informado.

#### Scenario: Id existente
- **WHEN** o usuário executa `done 1`
- **THEN** a tarefa 1 passa a aparecer como `[x]`
"""

DESIGN = "# Design\n\n## Context\n\nCLI simples.\n\n## Decisions\n\nAlterar `todo/cli.py`.\n"


def tasks_md(done: bool) -> str:
    mark = "x" if done else " "
    return f"# Tasks\n\n## 1. Comando\n\n- [{mark}] 1.1 Implementar `done`\n- [{mark}] 1.2 Testar `done`\n"


def _run(ws):
    def run(*cmd):
        return subprocess.run(list(cmd), cwd=ws, capture_output=True, text=True, timeout=120)

    return run


@pytest.fixture
def workspace(tmp_path):
    ws = tmp_path / "ws"
    shutil.copytree(TOY, ws, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    run = _run(ws)
    assert run("openspec", "new", "change", CHANGE).returncode == 0
    return ws


def write_change(ws, *, tasks_done=None, with_tasks=True):
    c = ws / "openspec" / "changes" / CHANGE
    (c / "proposal.md").write_text(PROPOSAL)
    (c / "specs" / "todo-cli").mkdir(parents=True, exist_ok=True)
    (c / "specs" / "todo-cli" / "spec.md").write_text(SPEC)
    (c / "design.md").write_text(DESIGN)
    if with_tasks:
        (c / "tasks.md").write_text(tasks_md(bool(tasks_done)))


def test_propose_complete_and_valid(workspace):
    write_change(workspace)
    run = _run(workspace)
    locator = ChangeLocator(run)
    result = propose_check(run, locator)()
    assert result.ok, result.detail
    assert locator.found == CHANGE


def test_propose_missing_artifact(workspace):
    write_change(workspace, with_tasks=False)
    run = _run(workspace)
    result = propose_check(run, ChangeLocator(run))()
    assert not result.ok
    assert "tasks" in result.detail


def test_propose_invalid_change(workspace):
    write_change(workspace)
    spec = workspace / "openspec" / "changes" / CHANGE / "specs" / "todo-cli" / "spec.md"
    spec.write_text(SPEC.replace("#### Scenario", "### Cenario quebrado"))
    run = _run(workspace)
    result = propose_check(run, ChangeLocator(run))()
    assert not result.ok
    assert "validate" in result.detail


def test_propose_without_change(tmp_path):
    ws = tmp_path / "vazio"
    shutil.copytree(TOY, ws, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    run = _run(ws)
    result = propose_check(run, ChangeLocator(run))()
    assert not result.ok and "nenhuma change nova" in result.detail


def test_apply_tasks_done_and_tests_pass(workspace):
    write_change(workspace, tasks_done=True)
    run = _run(workspace)
    result = apply_check(run, ChangeLocator(run), test_cmd=TEST_CMD)()
    assert result.ok, result.detail


def test_apply_tasks_pending(workspace):
    write_change(workspace, tasks_done=False)
    run = _run(workspace)
    result = apply_check(run, ChangeLocator(run), test_cmd=TEST_CMD)()
    assert not result.ok
    assert "0/2" in result.detail


def test_apply_tests_failing_records_output(workspace):
    write_change(workspace, tasks_done=True)
    (workspace / "tests" / "test_falha.py").write_text("def test_falha():\n    assert 1 == 2, 'falha proposital'\n")
    run = _run(workspace)
    log = ApplyCheckLog()
    result = apply_check(run, ChangeLocator(run), test_cmd=TEST_CMD, log=log)()
    assert not result.ok
    assert "testes falhando" in result.detail
    assert "falha proposital" in log.last_test_output


def test_locator_ignores_changes_that_existed_before(workspace):
    """O alvo já tinha uma change ativa: a do Dev é a nova."""
    run = _run(workspace)
    baseline = ["mudanca-antiga"]
    assert run("openspec", "new", "change", "mudanca-antiga").returncode == 0
    write_change(workspace)
    locator = ChangeLocator(run, baseline=baseline)
    assert propose_check(run, locator)().ok
    assert locator.found == CHANGE
    assert ChangeLocator(run)()[0] is None  # sem baseline, duas changes ativas são ambíguas


def test_repo_config_defaults_and_values(tmp_path):
    assert load_repo_config(tmp_path).test_cmd == ("python", "-m", "pytest", "-q")
    assert load_repo_config(tmp_path).trivial_fixes == ()
    (tmp_path / ".factory.toml").write_text('[checks]\ntest = "make test"\n[review]\ntrivial_fixes = ["ruff format ."]\n')
    cfg = load_repo_config(tmp_path)
    assert cfg.test_cmd == ("make", "test") and cfg.trivial_fixes == ("ruff format .",)
    (tmp_path / ".factory.toml").write_text('[review]\ntrivial_fixes = "ruff"\n')
    with pytest.raises(RepoConfigError):
        load_repo_config(tmp_path)
