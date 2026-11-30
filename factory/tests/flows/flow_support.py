"""Dependências falsas do motor de fluxos: sandbox sem container e um "agente" com roteiro.

O roteiro é por tarefa: `{"plan": [("ok", {...}), ...], "scan#1": [("timeout",)]}`. A chave pode ser a instância
exata (`scan@2#1`), a instância sem as voltas (`scan#1`) ou o nome da tarefa (`scan`). Cada acompanhamento
consome o próximo comportamento; o último se repete.

Comportamentos:
- ("ok", conteúdo): grava o conteúdo no arquivo de saída pedido na última mensagem e devolve a conferência;
  o conteúdo pode ser um objeto (vira JSON), um texto ou uma função `(instância, texto enviado) -> conteúdo`;
- ("sleep_ok", segundos, conteúdo): espera e grava (para medir o paralelismo);
- ("noop",): não grava nada e devolve a conferência;
- ("erro", motivo), ("timeout",): a etapa termina assim;
- ("wait_stop", segundos): só termina com o pedido de parada (ou em `segundos`, como tempo esgotado);
- ("crash", exceção): levanta a exceção (simula a queda do processo no meio da etapa).
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from factory.flows import model
from factory.flows.catalog import Resolved
from factory.flows.compile import compile_flow
from factory.session import Outcome, StepCounters, StepResult

OUTPUT_RE = re.compile(r"Output file: `([^`]+)`")
BUILTIN = Path(model.__file__).resolve().parent / "builtin"


@dataclass
class FakeSandbox:
    run_id: str
    run_dir: Path

    @property
    def workspace(self) -> Path:
        return self.run_dir / "workspace"


class FakeAgents:
    def __init__(self, script: dict[str, list[tuple]]) -> None:
        self.script = {k: list(v) for k, v in script.items()}
        self.sent: list[tuple[str, str, str, str | None]] = []  # (sessão, chave, texto, agente)
        self.sessions: dict[str, str] = {}  # sessão -> instância
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.aborted: list[str] = []
        self.follows: list[str] = []

    def behavior(self, inst: str) -> tuple:
        base = re.sub(r"@\d+", "", inst)
        for key in (inst, base, base.split("#")[0]):
            if key in self.script:
                queue = self.script[key]
                with self.lock:
                    return queue.pop(0) if len(queue) > 1 else queue[0]
        raise AssertionError(f"sem roteiro para {inst}")

    def last_text(self, session: str) -> str:
        texts = [t for s, _, t, _ in self.sent if s == session]
        return texts[-1] if texts else ""

    def keys(self) -> list[str]:
        return [k for _, k, _, _ in self.sent]


class FakeDriver:
    def __init__(self, agents: FakeAgents, sandbox: FakeSandbox, progress=None) -> None:
        self.agents, self.sandbox = agents, sandbox
        self.progress = progress or (lambda _: None)

    def create_session(self, title: str) -> str:
        with self.agents.lock:
            sid = f"ses_{len(self.agents.sessions) + 1}"
            self.agents.sessions[sid] = title.split(": ", 1)[-1]
        return sid

    def already_sent(self, session: str, key: str) -> bool:
        return any(s == session and k == key for s, k, _, _ in self.agents.sent)

    def send(self, session: str, key: str, text: str, *, agent: str | None = None, model=None, tools=None) -> bool:
        if self.already_sent(session, key):
            return False
        with self.agents.lock:
            self.agents.sent.append((session, key, text, agent))
        return True

    def _write(self, inst: str, session: str, content: Any) -> None:
        text = self.agents.last_text(session)
        m = OUTPUT_RE.search(text)
        assert m, f"a mensagem para {inst} não diz o arquivo de saída: {text!r}"
        path = self.sandbox.workspace / m.group(1)
        path.parent.mkdir(parents=True, exist_ok=True)
        value = content(inst, text) if callable(content) else content
        path.write_text(value if isinstance(value, str) else json.dumps(value))

    def follow(self, step: str, session: str, *, check, timeout_active_s, counters=None, expect_send_key=None,
               should_stop=None) -> StepResult:
        c = counters or StepCounters()
        c.tool_calls += 1
        c.active_s += 1.0
        self.agents.follows.append(step)
        self.progress({"etapa": step, "tipo": "ferramenta", "ferramenta": "bash"})
        b = self.agents.behavior(step)
        kind = b[0]
        if kind in ("ok", "sleep_ok"):
            with self.agents.lock:
                self.agents.active += 1
                self.agents.peak = max(self.agents.peak, self.agents.active)
            try:
                if kind == "sleep_ok":
                    time.sleep(b[1])
                self._write(step, session, b[-1])
            finally:
                with self.agents.lock:
                    self.agents.active -= 1
            r = check()
            return StepResult(Outcome.COMPLETED if r.ok else Outcome.INCOMPLETE, r.detail, c)
        if kind == "noop":
            r = check()
            return StepResult(Outcome.COMPLETED if r.ok else Outcome.INCOMPLETE, r.detail, c)
        if kind == "erro":
            return StepResult(Outcome.ERROR, b[1], c)
        if kind == "timeout":
            return StepResult(Outcome.TIMEOUT, "tempo esgotado", c)
        if kind == "wait_stop":
            deadline = time.monotonic() + b[1]
            with self.agents.lock:
                self.agents.active += 1
            try:
                while time.monotonic() < deadline:
                    if should_stop is not None and should_stop():
                        with self.agents.lock:
                            self.agents.aborted.append(step)
                        return StepResult(Outcome.STOPPED, "interrompida pelo operador", c)
                    time.sleep(0.01)
            finally:
                with self.agents.lock:
                    self.agents.active -= 1
            return StepResult(Outcome.TIMEOUT, "o pedido de parada não chegou", c)
        if kind == "crash":
            raise b[1]
        raise AssertionError(kind)


class FakeFlowDeps:
    def __init__(self, runs_dir: Path, agents: FakeAgents) -> None:
        self.settings = SimpleNamespace(runs_dir=runs_dir, max_resumes=2)
        self.agents = agents
        self.provisioned: list[dict[str, Any]] = []
        self.torn_down: list[str] = []
        self.gate = threading.Event()  # o teste pode segurar o provisionamento (gate.clear())
        self.gate.set()
        self.provision_error: Exception | None = None
        self.open_error: Exception | None = None

    def provision(self, run_id, *, image, agents, scope):
        assert self.gate.wait(20), "o teste não liberou o provisionamento"
        if self.provision_error is not None:
            raise self.provision_error
        self.provisioned.append({"run_id": run_id, "image": image, "agents": sorted(agents), "scope": scope})
        sb = FakeSandbox(run_id, (self.settings.runs_dir / run_id).resolve())
        sb.workspace.mkdir(parents=True, exist_ok=True)
        return sb

    @contextlib.contextmanager
    def open(self, run_id, progress=None):
        if self.open_error is not None:
            raise self.open_error
        sb = FakeSandbox(run_id, (self.settings.runs_dir / run_id).resolve())
        yield sb, FakeDriver(self.agents, sb, progress)

    def spend(self, run_id, *, settled=False):
        return {name: 0.01 for name in sorted({p for p in self.provisioned[-1]["agents"]})} if self.provisioned else {}

    def teardown(self, run_id):
        self.torn_down.append(run_id)

    def scope_summary(self, scope):
        import ipaddress

        return {"cidr": scope, "enderecos": ipaddress.ip_network(scope).num_addresses, "excluidos": []}


def agent_doc(name: str, **spec) -> model.AgentDoc:
    doc = model.parse({"apiVersion": "orcstrator/v1alpha1", "kind": "Agent", "metadata": {"name": name},
                       "spec": {"systemPrompt": f"Você é {name}.", "model": "mock-model", "budgetUsd": 0.1, **spec}})
    assert isinstance(doc, model.AgentDoc)
    return doc


def template_doc(tasks: list[dict], params: list[dict] | None = None, egress: str | None = None) -> dict:
    sandbox = {"image": "img:1", **({"egress": egress} if egress else {})}
    return {"apiVersion": "orcstrator/v1alpha1", "kind": "FlowTemplate", "metadata": {"name": "teste"},
            "spec": {"arguments": {"parameters": params or []}, "sandbox": sandbox, "tasks": tasks}}


def agent_task(name: str, deps: list[str] | None = None, *, prompt: str = "faça", out: str | None = None,
               schema: dict | None = None, ref: str = "a1") -> dict:
    output = {"file": out or f"{name}.json", **({"schema": schema} if schema else {})}
    return {"name": name, "dependencies": deps or [], "agent": {"ref": ref, "prompt": prompt, "output": output}}


class Flow:
    """Um Run de um template, com o checkpointer em memória (compartilhável entre "processos")."""

    def __init__(self, tmp: Path, template: dict, script: dict[str, list[tuple]], *, agents: dict | None = None,
                 thread: str = "t1", saver: InMemorySaver | None = None, fakes: FakeAgents | None = None,
                 version: int = 1) -> None:
        self.agents_docs = agents or {"a1": agent_doc("a1")}
        self.doc = model.parse(template, agent_exists=self.agents_docs.__contains__)
        self.fakes = fakes or FakeAgents(script)
        self.deps = FakeFlowDeps(tmp / "runs", self.fakes)
        self.saver = saver or InMemorySaver()
        self.resolved = Resolved(self.doc, version, self.agents_docs, {n: 1 for n in self.agents_docs})
        self.graph = compile_flow(self.resolved, self.deps, checkpointer=self.saver)
        self.thread = thread

    def config(self, operator: Any = None) -> dict:
        conf: dict[str, Any] = {"thread_id": self.thread}
        if operator is not None:
            conf["operador"] = operator
        return {"configurable": conf}

    def start(self, parameters: dict | None = None) -> dict:
        args = model.resolve_arguments(self.doc, parameters or {})
        return self.graph.invoke({"parameters": args}, self.config(), durability="sync")

    def resume(self, answer: Any, operator: Any = None) -> dict:
        return self.graph.invoke(Command(resume=answer), self.config(operator), durability="sync")

    def proceed(self) -> dict:
        """Chamar o grafo sem entrada nova, como a retomada do servidor depois de um reinício."""
        return self.graph.invoke(None, self.config(), durability="sync")

    def state(self) -> dict:
        return dict(self.graph.get_state(self.config()).values)

    def pending(self) -> dict | None:
        snapshot = self.graph.get_state(self.config())
        found = [i.value for t in snapshot.tasks for i in t.interrupts]
        return found[0] if found else None

    def run_dir(self) -> Path:
        return Path(self.state()["run_dir"])
