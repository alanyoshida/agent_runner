"""Execução headless de um item de roadmap: propose -> apply, conferidos por artefatos.

Cada execução tem um sandbox próprio, uma branch própria no workspace e um relatório
(`report.json` e `report.md`) gravado mesmo quando falha.
"""

from __future__ import annotations

import json
import secrets
import statistics
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from orcspike import sandbox as sbx
from orcspike.checks import ApplyCheckLog, ChangeLocator, Executor, apply_check, propose_check
from orcspike.config import MODEL_ALIAS, RUNS_DIR, Settings
from orcspike.gateway import Gateway
from orcspike.item import RoadmapItem
from orcspike.session import Answerer, HttpOpenCodeAPI, Outcome, SessionDriver, StepResult

HEADLESS_PREAMBLE = (
    "Você está rodando sem uma pessoa acompanhando no terminal. "
    "Pergunte somente se a dúvida for bloqueante e, quando perguntar, use a ferramenta de pergunta (question). "
    "Para qualquer outra dúvida, decida, registre a suposição no design.md da change e continue."
)


def propose_arguments(item: RoadmapItem) -> str:
    return (
        f"{item.title}\n\n{item.description}\n\n"
        f"Use o nome de change `{item.change_name}`.\n\n{HEADLESS_PREAMBLE}"
    )


def apply_arguments(change: str) -> str:
    return (
        f"{change}\n\nImplemente todas as tarefas da change `{change}`, marcando cada uma no tasks.md ao concluir. "
        "Antes de terminar, rode `python -m pytest` e garanta que a suíte inteira passa.\n\n"
        f"{HEADLESS_PREAMBLE}"
    )


class Driver(Protocol):
    def create_session(self, title: str) -> str: ...
    def run_step(self, step: str, session_id: str, **kw: Any) -> StepResult: ...


@dataclass
class StepRecord:
    name: str
    result: StepResult
    commit: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "commit": self.commit, **self.result.to_dict()}


@dataclass
class RunReport:
    run_id: str
    item: RoadmapItem
    model: str
    mode: str
    started_at: str
    branch: str = ""
    change: str | None = None
    steps: list[StepRecord] = field(default_factory=list)
    final: str = "falha"
    failed_step: str | None = None
    cause: str = ""
    cost_usd: float | None = None
    wall_s: float = 0.0
    test_output: str = ""

    @property
    def success(self) -> bool:
        return self.final == "sucesso"

    def totals(self) -> dict[str, Any]:
        tokens: dict[str, int] = {}
        for s in self.steps:
            for k, v in s.result.tokens.items():
                tokens[k] = tokens.get(k, 0) + v
        return {
            "questions": sum(len(s.result.questions) for s in self.steps),
            "resumes": sum(s.result.resumes for s in self.steps),
            "tool_calls": sum(s.result.tool_calls for s in self.steps),
            "tokens": tokens,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "item": {"id": self.item.id, "title": self.item.title},
            "model": self.model,
            "mode": self.mode,
            "started_at": self.started_at,
            "branch": self.branch,
            "change": self.change,
            "final": self.final,
            "failed_step": self.failed_step,
            "cause": self.cause,
            "cost_usd": self.cost_usd,
            "wall_s": round(self.wall_s, 1),
            "totals": self.totals(),
            "steps": [s.to_dict() for s in self.steps],
            "test_output": self.test_output,
        }

    def to_markdown(self) -> str:
        t = self.totals()
        cost = f"US$ {self.cost_usd:.4f}" if self.cost_usd is not None else "não lido"
        lines = [
            f"# Execução {self.run_id}",
            "",
            f"- **Item:** {self.item.id}: {self.item.title}",
            f"- **Resultado final:** {self.final}" + (f" (etapa {self.failed_step})" if self.failed_step else ""),
            f"- **Change:** {self.change or '-'}",
            f"- **Branch:** {self.branch or '-'}",
            f"- **Modelo:** {self.model} | **Modo:** {self.mode}",
            f"- **Duração total:** {self.wall_s:.0f}s | **Custo:** {cost}",
            f"- **Perguntas:** {t['questions']} | **Retomadas:** {t['resumes']} | **Chamadas de ferramenta:** {t['tool_calls']}",
            f"- **Tokens:** {t['tokens']}",
        ]
        if self.cause:
            lines += ["", "## Causa", "", "```", self.cause.strip()[:3000], "```"]
        lines += ["", "## Etapas", "", "| Etapa | Resultado | Ativo (s) | Total (s) | Perguntas | Retomadas | Ferramentas | Commit |", "|---|---|---|---|---|---|---|---|"]
        for s in self.steps:
            r = s.result
            lines.append(
                f"| {s.name} | {r.outcome.value} | {r.active_s:.0f} | {r.wall_s:.0f} | {len(r.questions)} | {r.resumes} | {r.tool_calls} | {s.commit or '-'} |"
            )
        for s in self.steps:
            if s.result.questions:
                lines += ["", f"### Perguntas em {s.name}", ""]
                for q in s.result.questions:
                    lines.append(f"- {' | '.join(x.get('question', '') for x in q['questions'])} -> {q.get('answers', 'sem resposta')}")
        return "\n".join(lines) + "\n"

    def write(self, run_dir: Path) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "report.json").write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False))
        (run_dir / "report.md").write_text(self.to_markdown())


def commit_step(run: Executor, step: str, change: str) -> str | None:
    run("git", "add", "-A")
    proc = run("git", "commit", "-q", "--allow-empty", "-m", f"orcspike({step}): {change}")
    if proc.returncode != 0:
        return None
    return run("git", "rev-parse", "--short", "HEAD").stdout.strip() or None


class ChangeRun:
    """Conduz propose e apply de um item numa sessão e confere cada etapa por artefatos."""

    def __init__(
        self,
        report: RunReport,
        driver: Driver,
        run: Executor,
        settings: Settings,
        *,
        answerer: Answerer | None,
        test_cmd: tuple[str, ...] | None = None,
    ) -> None:
        self.report = report
        self.driver = driver
        self.run = run
        self.settings = settings
        self.answerer = answerer
        self.test_cmd = test_cmd

    def _step(self, name: str, session_id: str, command: str, arguments: str, check, timeout_s: float) -> StepRecord:
        result = self.driver.run_step(
            name, session_id,
            command=command, arguments=arguments, check=check,
            timeout_active_s=timeout_s, answerer=self.answerer, max_resumes=self.settings.max_resumes,
        )
        record = StepRecord(name, result)
        self.report.steps.append(record)
        return record

    def _fail(self, record: StepRecord) -> RunReport:
        self.report.final = "falha"
        self.report.failed_step = record.name
        self.report.cause = f"{record.result.outcome.value}: {record.result.detail}"
        return self.report

    def execute(self) -> RunReport:
        item = self.report.item
        self.report.branch = f"orcspike/{self.report.run_id}"
        self.run("git", "checkout", "-q", "-b", self.report.branch)
        session_id = self.driver.create_session(f"{item.id}: {item.title}")
        locator = ChangeLocator(self.run, expected=item.change_name)

        propose = self._step(
            "propose", session_id, "opsx-propose", propose_arguments(item),
            propose_check(self.run, locator), self.settings.propose_timeout_s,
        )
        self.report.change = locator.found
        if propose.result.outcome is not Outcome.COMPLETED:
            return self._fail(propose)
        propose.commit = commit_step(self.run, "propose", locator.found or item.change_name)

        log = ApplyCheckLog()
        kw = {"test_cmd": self.test_cmd} if self.test_cmd else {}
        apply = self._step(
            "apply", session_id, "opsx-apply", apply_arguments(locator.found or item.change_name),
            apply_check(self.run, locator, log=log, **kw), self.settings.apply_timeout_s,
        )
        self.report.test_output = log.last_test_output
        if apply.result.outcome is not Outcome.COMPLETED:
            return self._fail(apply)
        apply.commit = commit_step(self.run, "apply", locator.found or item.change_name)
        self.report.final = "sucesso"
        return self.report


def new_run_id(prefix: str = "run") -> str:
    return f"{prefix}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"


def execute_run(
    item: RoadmapItem,
    settings: Settings,
    *,
    mode: str = "auto",
    answerer: Answerer | None = None,
    model: str = MODEL_ALIAS,
    runs_dir: Path = RUNS_DIR,
    run_id: str | None = None,
) -> RunReport:
    """Provisiona o sandbox, executa propose -> apply e remove o sandbox. Sempre grava o relatório."""
    run_id = run_id or new_run_id()
    run_dir = runs_dir / run_id
    report = RunReport(
        run_id=run_id, item=item, model=model, mode=mode,
        started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    started = time.monotonic()
    gateway = Gateway(settings.litellm_url, settings.litellm_master_key)
    sandbox = None
    api = None
    try:
        sandbox = sbx.provision(run_id, settings, gateway, model=model, runs_dir=runs_dir)
        api = HttpOpenCodeAPI(sandbox.base_url, sandbox.auth)
        driver = SessionDriver(api, run_dir / "events.jsonl")
        ChangeRun(report, driver, sandbox.exec, settings, answerer=answerer).execute()
    except Exception as exc:  # o relatório precisa registrar qualquer falha
        report.final = "falha"
        report.failed_step = report.failed_step or ("provisionamento" if sandbox is None else "execucao")
        report.cause = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=5)}"
    finally:
        if sandbox is not None:
            try:
                report.cost_usd = gateway.settled_spend(sandbox.key.key).spend_usd
            except Exception:
                report.cost_usd = None
        if api is not None:
            api.close()
        if sandbox is not None:
            try:
                sbx.remove(sandbox, gateway)
            except Exception as exc:
                report.cause += f"\nfalha ao remover o sandbox: {exc}"
        sbx.mark_inactive(run_dir) if run_dir.exists() else None
        gateway.close()
        report.wall_s = time.monotonic() - started
        report.write(run_dir)
    return report


# --- execuções repetidas ----------------------------------------------------------------------
def summarize(reports: list[RunReport]) -> dict[str, Any]:
    def avg(values: list[float]) -> float | None:
        values = [v for v in values if v is not None]
        return round(statistics.fmean(values), 4) if values else None

    totals = [r.totals() for r in reports]
    return {
        "runs": len(reports),
        "successes": sum(r.success for r in reports),
        "avg_wall_s": avg([r.wall_s for r in reports]),
        "avg_cost_usd": avg([r.cost_usd for r in reports]),
        "avg_questions": avg([t["questions"] for t in totals]),
        "avg_resumes": avg([t["resumes"] for t in totals]),
        "failures": [{"run_id": r.run_id, "step": r.failed_step, "cause": r.cause[:300]} for r in reports if not r.success],
        "run_ids": [r.run_id for r in reports],
    }


def write_summary(summary: dict[str, Any], batch_dir: Path) -> None:
    batch_dir.mkdir(parents=True, exist_ok=True)
    (batch_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    lines = [
        f"# Resumo: {summary['successes']} de {summary['runs']} execuções bem-sucedidas",
        "",
        f"- Duração média: {summary['avg_wall_s']}s",
        f"- Custo médio: US$ {summary['avg_cost_usd']}",
        f"- Perguntas por execução (média): {summary['avg_questions']}",
        f"- Retomadas por execução (média): {summary['avg_resumes']}",
        "",
        "## Execuções",
        "",
        *[f"- `{rid}`" for rid in summary["run_ids"]],
    ]
    if summary["failures"]:
        lines += ["", "## Falhas", "", *[f"- `{f['run_id']}` em {f['step']}: {f['cause']}" for f in summary["failures"]]]
    (batch_dir / "summary.md").write_text("\n".join(lines) + "\n")


def run_many(item: RoadmapItem, n: int, executor=execute_run, *, runs_dir: Path = RUNS_DIR, **kw: Any) -> tuple[list[RunReport], dict[str, Any], Path]:
    """Executa o mesmo item `n` vezes, cada uma num sandbox novo, e grava o resumo."""
    batch_id = new_run_id("batch")
    reports = [executor(item, run_id=f"{batch_id}-{i + 1}", runs_dir=runs_dir, **kw) for i in range(n)]
    summary = summarize(reports)
    batch_dir = runs_dir / batch_id
    write_summary(summary, batch_dir)
    return reports, summary, batch_dir
