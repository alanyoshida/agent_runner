"""Fakes para os testes do grafo: sandbox local (clone real do toy-repo), driver roteirizado e Produto.

O `FakeServer` faz o papel do servidor OpenCode e sobrevive a um "reinício" (um grafo novo, com deps
novas, sobre o mesmo checkpointer): é nele que se conta quantas vezes cada envio chegou.
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from factory import gitops
from factory.config import Settings
from factory.product import Answer, PreReview
from factory.sandbox import clone_target
from factory.session import CheckResult, Outcome, Question, StepCounters, StepResult

from test_checks import DESIGN, PROPOSAL, SPEC, tasks_md

CHANGE = "add-done-command"


# --- ações que o "agente" faz no workspace ------------------------------------------------------
def proposes(ws: Path) -> None:
    subprocess.run(["openspec", "new", "change", CHANGE], cwd=ws, capture_output=True)
    c = ws / "openspec" / "changes" / CHANGE
    (c / "proposal.md").write_text(PROPOSAL)
    (c / "specs" / "todo-cli").mkdir(parents=True, exist_ok=True)
    (c / "specs" / "todo-cli" / "spec.md").write_text(SPEC)
    (c / "design.md").write_text(DESIGN)
    (c / "tasks.md").write_text(tasks_md(False))


def adjusts(ws: Path) -> None:
    p = ws / "openspec" / "changes" / CHANGE / "design.md"
    p.write_text(p.read_text() + "\nAjuste pedido na aprovação.\n")


def applies(ws: Path) -> None:
    (ws / "openspec" / "changes" / CHANGE / "tasks.md").write_text(tasks_md(True))
    (ws / "todo" / "done.py").write_text("# implementação\n")


def touches(ws: Path) -> None:
    p = ws / "todo" / "done.py"
    p.write_text(p.read_text() + "# correção\n")


def verdict_text(result: str, blocking: int = 0) -> str:
    import json

    findings = [{"severidade": "bloqueante", "arquivo": "todo/done.py", "descricao": f"bloqueante {i}", "motivo": "cenário"}
                for i in range(blocking)]
    return "```json\n" + json.dumps({"resultado": result, "achados": findings}) + "\n```"


# --- servidor e driver --------------------------------------------------------------------------
@dataclass
class FakeServer:
    script: dict[str, list] = field(default_factory=dict)  # etapa -> comportamentos, em ordem
    sent: list[tuple] = field(default_factory=list)  # (sessão, chave, texto, model, tools)
    answers: list[tuple] = field(default_factory=list)  # (sessão, request_id, respostas)
    sessions: list[str] = field(default_factory=list)
    provisioned: list[str] = field(default_factory=list)
    torn_down: list[str] = field(default_factory=list)
    transcript_order: list[str] = field(default_factory=list)  # "transcricao"/"teardown", para checar a ordem
    sandbox_lost: bool = False
    calls: list[str] = field(default_factory=list)
    aborted: list[str] = field(default_factory=list)  # etapas abortadas por pedido de parada
    followed: list[tuple[str, str]] = field(default_factory=list)  # (etapa, sessão) de cada execução ou acompanhamento
    waiting: threading.Event = field(default_factory=threading.Event)  # uma etapa "wait_stop" começou

    def next(self, step: str):
        self.calls.append(step)
        queue = self.script.get(step) or []
        if not queue:
            raise AssertionError(f"sem comportamento roteirizado para a etapa {step!r}")
        return queue.pop(0)

    def keys(self) -> list[str]:
        return [k for _, k, *_ in self.sent]


class FakeDriver:
    def __init__(self, server: FakeServer, ws: Path, progress=None) -> None:
        self.server, self.ws = server, ws
        self.progress = progress or (lambda _: None)

    def create_session(self, title: str) -> str:
        sid = f"ses_{len(self.server.sessions) + 1}"
        self.server.sessions.append(sid)
        return sid

    def expand_command(self, command: str, arguments: str = "") -> str:
        return f"/{command} {arguments}"

    def send(self, session_id, send_key, text, *, model=None, tools=None) -> bool:
        if send_key in self.server.keys():
            return False
        self.server.sent.append((session_id, send_key, text, model, tools))
        return True

    def answer(self, session_id, request_id, answers) -> bool:
        if any(r == request_id for _, r, _ in self.server.answers):
            return False
        self.server.answers.append((session_id, request_id, answers))
        return True

    def _behave(self, step, check, counters, should_stop=None):
        c = counters or StepCounters()
        kind, arg = self.server.next(step)
        c.tool_calls += 1
        self.progress({"etapa": step, "tipo": "ferramenta", "ferramenta": "bash"})
        if kind == "wait_stop":  # etapa longa: só termina com o pedido de parada (ou em `arg` segundos)
            deadline = time.monotonic() + (arg or 10)
            self.server.waiting.set()
            while time.monotonic() < deadline:
                if should_stop is not None and should_stop():
                    self.server.aborted.append(step)
                    c.active_s += 1.5
                    c.tokens["output"] = c.tokens.get("output", 0) + 40  # o que o agente gastou até a parada
                    return StepResult(Outcome.STOPPED, "interrompida pelo operador", c)
                time.sleep(0.01)
            return StepResult(Outcome.TIMEOUT, "o pedido de parada não chegou", c)
        if kind == "crash":  # simula a morte do processo no meio da etapa
            raise arg
        if kind == "ok":
            if arg:
                arg(self.ws)
            r = check()
            return StepResult(Outcome.COMPLETED if r.ok else Outcome.INCOMPLETE, r.detail, c)
        if kind == "question":
            q = Question(arg["id"], arg["questions"])
            c.questions.append({"request_id": q.request_id, "questions": q.questions})
            return StepResult(Outcome.QUESTION, q.text(), c, q)
        if kind == "text":  # revisão: a última mensagem do Revisor
            c.last_message = arg
            return StepResult(Outcome.COMPLETED, "ok", c)
        if kind == "edit_and_text":  # Revisor que deixa alteração no workspace
            (self.ws / "todo" / "__init__.py").write_text("# revisor mexeu\n")
            c.last_message = arg
            return StepResult(Outcome.COMPLETED, "ok", c)
        return StepResult(Outcome(kind), arg, c)

    def run(self, step, session_id, *, send_key, check, timeout_active_s, counters=None, max_resumes=0,
            should_stop=None, **kw):
        self.server.followed.append((step, session_id))
        return self._behave(step, check, counters, should_stop)

    def follow(self, step, session_id, *, check, timeout_active_s, counters=None, expect_send_key=None, should_stop=None):
        self.server.followed.append((step, session_id))
        return self._behave(step, check, counters, should_stop)


@dataclass
class FakeSandbox:
    run_id: str
    run_dir: Path

    @property
    def workspace(self) -> Path:
        return self.run_dir / "workspace"

    def exec(self, *cmd: str, timeout: float = 600):
        return subprocess.run(list(cmd), cwd=self.workspace, capture_output=True, text=True, timeout=timeout)


class FakeProduct:
    def __init__(self, answers=None, prereviews=None) -> None:
        self.answers = list(answers or [])
        self.prereviews = list(prereviews or [])
        self.questions_seen: list = []
        self.decisions_seen: list[str] = []

    def answer_questions(self, item, summary, questions, decisions=""):
        self.questions_seen.append(questions)
        self.decisions_seen.append(decisions)
        return self.answers.pop(0)

    def prereview(self, item, summary, artifacts, decisions=""):
        assert "proposal.md" in artifacts
        self.decisions_seen.append(decisions)
        return self.prereviews.pop(0) if self.prereviews else PreReview("alinhada", [])


class FakeDeps:
    def __init__(self, server: FakeServer, runs_dir: Path, product: FakeProduct | None = None) -> None:
        self.server = server
        self.settings = Settings(litellm_master_key="x", litellm_url="http://127.0.0.1:1", runs_dir=runs_dir,
                                 max_resumes=0, model_mode="mock-model")
        self._product = product or FakeProduct()

    def provision(self, run_id, repo):
        sb = FakeSandbox(run_id, (self.settings.runs_dir / run_id).resolve())
        clone_target(repo, sb.workspace, f"factory/{run_id}")
        self.server.provisioned.append(run_id)
        return sb

    @contextlib.contextmanager
    def open(self, run_id, progress=None):
        sb = FakeSandbox(run_id, (self.settings.runs_dir / run_id).resolve())
        yield sb, FakeDriver(self.server, sb.workspace, progress)

    def product(self, run_id):
        return self._product

    def review_model(self):
        return {"providerID": "litellm-review", "modelID": "mock-model"}

    def spend(self, run_id, *, settled=False):
        return {"dev": 0.01, "review": 0.002, "product": 0.001}

    def transcripts(self, run_id, sessions):
        self.server.transcript_order.append("transcricao")
        if self.server.sandbox_lost:
            return {}, {name: "sandbox não existe mais" for name in sessions}
        return {name: [{"info": {"id": f"msg_{name}", "role": "assistant"}, "parts": [{"type": "text", "text": sid}]}]
                for name, sid in sessions.items()}, {}

    def teardown(self, run_id):
        self.server.transcript_order.append("teardown")
        self.server.torn_down.append(run_id)


def make_target(tmp_path: Path, *, trivial: str = "") -> Path:
    from factory.cli import main as cli_main

    repo = tmp_path / "alvo"
    assert cli_main(["toy-repo", str(repo)]) == 0
    import json

    toml = f'[checks]\ntest = "{sys.executable} -m pytest -q -p no:cacheprovider"\n'
    if trivial:
        toml += f"[review]\ntrivial_fixes = [{json.dumps(trivial)}]\n"
    (repo / ".factory.toml").write_text(toml)
    gitops.git(repo, "add", "-A")
    gitops.git(repo, *gitops.GIT_IDENTITY, "commit", "-q", "-m", "config da fábrica")
    return repo


def answer(action, answer=None, citation="", source="", reason="") -> Answer:
    return Answer("?", action, answer or [], citation, source, reason)


QUESTIONS3 = {
    "id": "que_1",
    "questions": [
        {"question": "Níveis?", "custom": True, "options": [{"label": "Três"}, {"label": "Cinco"}]},
        {"question": "Padrão?", "custom": True, "options": []},
        {"question": "Editar?", "custom": False, "options": [{"label": "Sim"}, {"label": "Não"}]},
    ],
}
