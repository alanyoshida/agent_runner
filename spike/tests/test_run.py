"""Sequência propose -> apply, commits, relatório e resumo, com driver falso e workspace local."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import orcspike.run as runmod
from orcspike.cli import build_parser
from orcspike.config import Settings
from orcspike.item import RoadmapItem
from orcspike.run import ChangeRun, RunReport, run_many, summarize
from orcspike.session import CheckResult, Outcome, StepResult

from test_checks import CHANGE, DESIGN, PROPOSAL, SPEC, TOY, tasks_md

ITEM = RoadmapItem(id="item-1", title="Add done command", description="Adicionar `done <id>`.")
SETTINGS = Settings(
    litellm_master_key="x", litellm_url="http://127.0.0.1:1", run_budget_usd=1, propose_timeout_s=10,
    apply_timeout_s=10, max_resumes=0, ready_timeout_s=1, provider_model="",
)
TEST_CMD = (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")


def local_runner(ws):
    def run(*cmd):
        return subprocess.run(list(cmd), cwd=ws, capture_output=True, text=True, timeout=120)

    return run


class FakeDriver:
    """Simula o agente: em cada etapa executa uma ação no workspace e devolve o que a conferência disser."""

    def __init__(self, actions):
        self.actions = dict(actions)
        self.steps = []

    def create_session(self, title):
        return "ses_fake"

    def run_step(self, step, session_id, *, check, **kw):
        self.steps.append(step)
        action = self.actions.get(step)
        if isinstance(action, StepResult):
            return action
        if action:
            action()
        result = check()
        return StepResult(Outcome.COMPLETED if result.ok else Outcome.INCOMPLETE, result.detail)


@pytest.fixture
def workspace(tmp_path):
    ws = tmp_path / "ws"
    shutil.copytree(TOY, ws, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    run = local_runner(ws)
    run("git", "init", "-q", "-b", "main")
    run("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
    run("openspec", "init", "--tools", "none", "--no-animation", ".")
    return ws


def agent_proposes(ws):
    def act():
        subprocess.run(["openspec", "new", "change", CHANGE], cwd=ws, capture_output=True)
        c = ws / "openspec" / "changes" / CHANGE
        (c / "proposal.md").write_text(PROPOSAL)
        (c / "specs" / "todo-cli").mkdir(parents=True, exist_ok=True)
        (c / "specs" / "todo-cli" / "spec.md").write_text(SPEC)
        (c / "design.md").write_text(DESIGN)
        (c / "tasks.md").write_text(tasks_md(False))

    return act


def agent_applies(ws):
    def act():
        (ws / "openspec" / "changes" / CHANGE / "tasks.md").write_text(tasks_md(True))

    return act


def report_for(run_id="r1"):
    return RunReport(run_id=run_id, item=ITEM, model="mock-model", mode="auto", started_at="now")


@pytest.fixture(autouse=True)
def git_identity(monkeypatch):
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(k, v)


def test_apply_not_started_when_propose_not_completed(workspace):
    driver = FakeDriver({"propose": StepResult(Outcome.INCOMPLETE, "faltou tasks.md")})
    report = ChangeRun(report_for(), driver, local_runner(workspace), SETTINGS, answerer=None, test_cmd=TEST_CMD).execute()
    assert driver.steps == ["propose"]
    assert report.final == "falha" and report.failed_step == "propose"
    assert "faltou tasks.md" in report.cause


def test_full_run_commits_each_step_on_own_branch(workspace):
    driver = FakeDriver({"propose": agent_proposes(workspace), "apply": agent_applies(workspace)})
    report = ChangeRun(report_for("r2"), driver, local_runner(workspace), SETTINGS, answerer=None, test_cmd=TEST_CMD).execute()

    assert report.success, report.cause
    assert driver.steps == ["propose", "apply"]
    assert report.change == CHANGE
    log = local_runner(workspace)("git", "log", "--format=%s", "main..orcspike/r2").stdout.splitlines()
    assert log == [f"orcspike(apply): {CHANGE}", f"orcspike(propose): {CHANGE}"]
    assert all(s.commit for s in report.steps)


def test_apply_check_failure_stops_run(workspace):
    driver = FakeDriver({"propose": agent_proposes(workspace), "apply": None})  # agente não marca as tarefas
    report = ChangeRun(report_for(), driver, local_runner(workspace), SETTINGS, answerer=None, test_cmd=TEST_CMD).execute()
    assert report.failed_step == "apply"
    assert "0/2" in report.cause


class _FakeSandbox:
    def __init__(self, run_dir):
        self.run_dir = run_dir
        self.base_url = "http://127.0.0.1:1"
        self.auth = ("opencode", "x")
        self.key = type("K", (), {"key": "sk-virtual"})()
        self.exec = local_runner(run_dir)


class _FakeGateway:
    def __init__(self, *a, **kw):
        pass

    def settled_spend(self, key):
        return type("S", (), {"spend_usd": 0.42})()

    def close(self):
        pass


def test_report_written_and_sandbox_removed_on_failure(tmp_path, monkeypatch):
    removed = []
    monkeypatch.setattr(runmod, "Gateway", _FakeGateway)
    monkeypatch.setattr(runmod.sbx, "provision", lambda run_id, *a, runs_dir, **kw: _FakeSandbox((runs_dir / run_id)))
    monkeypatch.setattr(runmod.sbx, "remove", lambda sb, gw: removed.append(sb))

    class Boom:
        def __init__(self, *a, **kw):
            raise RuntimeError("servidor caiu no meio")

    monkeypatch.setattr(runmod, "HttpOpenCodeAPI", Boom)
    (tmp_path / "rX").mkdir()
    report = runmod.execute_run(ITEM, SETTINGS, runs_dir=tmp_path, run_id="rX")

    assert report.final == "falha"
    assert "servidor caiu no meio" in report.cause
    assert len(removed) == 1
    data = json.loads((tmp_path / "rX" / "report.json").read_text())
    assert data["final"] == "falha" and data["cost_usd"] == 0.42
    assert "servidor caiu no meio" in (tmp_path / "rX" / "report.md").read_text()


def test_provision_failure_still_writes_report(tmp_path, monkeypatch):
    monkeypatch.setattr(runmod, "Gateway", _FakeGateway)

    def fail(*a, **kw):
        raise runmod.sbx.SandboxError("não ficou pronto")

    monkeypatch.setattr(runmod.sbx, "provision", fail)
    report = runmod.execute_run(ITEM, SETTINGS, runs_dir=tmp_path, run_id="rY")
    assert report.failed_step == "provisionamento"
    assert (tmp_path / "rY" / "report.json").exists()


def test_report_markdown_has_per_step_metrics():
    r = report_for()
    r.steps.append(runmod.StepRecord("propose", StepResult(Outcome.COMPLETED, "ok", active_s=12, wall_s=15, resumes=1, tool_calls=4,
                                                        questions=[{"request_id": "q", "questions": [{"question": "Mensal?"}], "answers": [["sim"]]}],
                                                        tokens={"input": 10, "output": 5}), commit="abc123"))
    r.final, r.cost_usd = "sucesso", 0.1
    md = r.to_markdown()
    assert "| propose | concluida | 12 | 15 | 1 | 1 | 4 | abc123 |" in md
    assert "Mensal?" in md and "US$ 0.1000" in md
    assert r.totals()["tokens"] == {"input": 10, "output": 5}


def test_run_many_summary(tmp_path):
    outcomes = iter(["sucesso", "falha", "sucesso"])

    def fake_executor(item, *, run_id, runs_dir, **kw):
        rep = report_for(run_id)
        rep.final = next(outcomes)
        rep.failed_step = None if rep.final == "sucesso" else "apply"
        rep.wall_s, rep.cost_usd = 100.0, 0.5
        return rep

    reports, summary, batch_dir = run_many(ITEM, 3, executor=fake_executor, runs_dir=tmp_path)
    assert len({r.run_id for r in reports}) == 3
    assert summary["runs"] == 3 and summary["successes"] == 2
    assert summary["avg_wall_s"] == 100.0 and summary["avg_cost_usd"] == 0.5
    assert summary["failures"][0]["step"] == "apply"
    assert "2 de 3" in (batch_dir / "summary.md").read_text()
    assert summarize([])["runs"] == 0


def test_cli_help_describes_options(capsys):
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run", "--help"])
    out = capsys.readouterr().out
    for opt in ("--item", "--mode", "--runs", "--model"):
        assert opt in out
