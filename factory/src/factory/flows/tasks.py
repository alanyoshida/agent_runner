"""Nós genéricos do grafo de um fluxo declarado (design D4, D5 e D7).

Regras que valem para todos:
- Envio a uma sessão tem chave única (`<run>:<instância>[:tentativaN][:retomadaN]`): o driver não reenvia.
  Uma instância é a tarefa com a volta de cada `repeatUntil` que a contém (`scan@2`) e, num ramo de
  `forEach`, o índice do item (`scan@2#3`). A sessão de cada instância fica num arquivo da pasta da execução,
  para a retomada depois de um reinício reencontrá-la.
- Antes do primeiro envio de uma instância, o arquivo de saída declarado é removido: uma saída velha nunca
  passa na conferência. Numa nova tentativa da mesma instância, o arquivo fica.
- A tarefa de agente só termina quando o arquivo de saída existe e passa no esquema (JSON) ou não está vazio
  (texto). Quando não passa, a mesma sessão recebe o erro, até o limite de retomadas.
- Portões e decisões de falha só montam a interrupção e validam a resposta; resposta inválida volta a
  interromper com o motivo. Toda decisão grava autor e momento no histórico.
- O paralelismo de um `forEach` é um semáforo do processo por instância (sonda 1.1, NOTES.md): todos os
  ramos entram no superpasso, só `parallelism` trabalham ao mesmo tempo.
"""

from __future__ import annotations

import ipaddress
import json
import operator
import re
import threading
from pathlib import Path
from typing import Annotated, Any, Callable, TypedDict

from jsonschema import Draft202012Validator, FormatChecker
from langgraph.config import get_stream_writer
from langgraph.types import Send, interrupt

from factory import sandbox as sbx
from factory.flows import expr, model
from factory.flows.catalog import Resolved
from factory.flows.report import write_flow_report
from factory.graph.nodes import action, authorship, should_stop_for, text_field
from factory.session import CheckResult, DriverError, Outcome, StepCounters

FINAL_DONE, FINAL_REJECTED, FINAL_ABORTED, FINAL_FAILED = "concluída", "rejeitada", "abortada", "falha"
END_NODE, PROVISION_NODE, FAILURE_NODE = "encerrar_run", "provisionar_sandbox", "falha_tarefa"
OUTPUT_LINE = "Output file: `{file}` (relative to the working directory)."


# --- estado -------------------------------------------------------------------------------------------
def merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


def merge_nested(a: dict | None, b: dict | None) -> dict:
    out = dict(a or {})
    for key, value in (b or {}).items():
        out[key] = {**(out.get(key) or {}), **(value or {})}
    return out


class FlowState(TypedDict, total=False):
    # identificação e sandbox
    run_id: str
    run_dir: str
    workspace: str
    provisionado: bool
    scope: str | None
    parameters: dict[str, Any]
    tarefa: str  # última tarefa iniciada fora de um ramo (para as listas)
    # resultados
    outputs: Annotated[dict[str, Any], merge]  # tarefa -> saída da instância mais recente
    gates: Annotated[dict[str, Any], merge]  # portão -> {"action", "fields"}
    iteration: Annotated[dict[str, int], merge]  # repeatUntil -> volta atual (começa em 1)
    rota: Annotated[dict[str, str], merge]  # destino escolhido por portões, junções e repetições
    attempts: Annotated[dict[str, int], merge]  # instância -> tentativa atual
    guidance: Annotated[dict[str, str], merge]  # instância -> orientação para a próxima tentativa
    modes: Annotated[dict[str, str], merge]  # instância -> "retry" | "adjust"
    foreach: Annotated[dict[str, Any], merge]  # instância do forEach -> {"items"}
    branches: Annotated[dict[str, Any], merge_nested]  # instância do forEach -> {índice: situação do ramo}
    ramo: dict[str, Any]  # entrada de um ramo (enviada por Send)
    falha: dict[str, Any] | None
    historico: Annotated[list[dict[str, Any]], operator.add]
    estado_final: str
    causa: str
    relatorio: str
    gasto: dict[str, float]


# --- utilitários --------------------------------------------------------------------------------------
def _writer() -> Callable[[dict[str, Any]], None]:
    try:
        return get_stream_writer()
    except Exception:  # fora de uma execução do grafo
        return lambda _: None


def make_run_id(config: dict[str, Any] | None) -> str:
    import time

    thread = str((((config or {}).get("configurable") or {}).get("thread_id")) or "")
    slug = re.sub(r"[^a-z0-9]", "", thread.lower())[:8] or f"{int(time.time()):x}"
    return f"r{time.strftime('%Y%m%d')}-{slug}"


_SEMAPHORES: dict[tuple[str, str], threading.BoundedSemaphore] = {}
_SEM_LOCK = threading.Lock()


def semaphore(thread_id: str, instance: str, parallelism: int) -> threading.BoundedSemaphore:
    with _SEM_LOCK:
        key = (thread_id, instance)
        if key not in _SEMAPHORES:
            _SEMAPHORES[key] = threading.BoundedSemaphore(parallelism)
        return _SEMAPHORES[key]


def forget_semaphores(thread_id: str) -> None:
    with _SEM_LOCK:
        for key in [k for k in _SEMAPHORES if k[0] == thread_id]:
            del _SEMAPHORES[key]


def scope_checker(scope: str | None) -> FormatChecker:
    """Verificador do formato `x-in-scope` ligado ao CIDR do Run (sonda 1.4: sem ele, o formato é ignorado)."""
    checker = FormatChecker()
    net = ipaddress.ip_network(scope, strict=False) if scope else None

    @checker.checks("x-in-scope", raises=ValueError)
    def in_scope(value: object) -> bool:
        if not isinstance(value, str):
            return True
        if net is None:
            raise ValueError("este Run não tem escopo de rede")
        if "/" in value:
            return ipaddress.ip_network(value, strict=False).subnet_of(net)
        return ipaddress.ip_address(value) in net

    return checker


def read_output(path: Path, rel: str, schema: dict[str, Any] | None, scope: str | None) -> tuple[bool, Any]:
    """(True, valor) se a saída passa; (False, motivo) se não. `.json` é lido e conferido pelo esquema."""
    if not path.is_file():
        return False, f"o arquivo `{rel}` não existe"
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() != ".json":
        return (True, text) if text.strip() else (False, f"o arquivo `{rel}` está vazio")
    try:
        data = json.loads(text)
    except ValueError as exc:
        return False, f"`{rel}` não é JSON válido: {exc}"
    if schema:
        validator = Draft202012Validator(schema, format_checker=scope_checker(scope))
        errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
        if errors:
            lines = []
            for e in errors[:10]:
                where = "/".join(str(p) for p in e.absolute_path) or "(raiz)"
                message = e.message
                if e.validator == "format" and e.validator_value == "x-in-scope":
                    message = f"{e.instance!r} está fora do escopo autorizado {scope}"
                lines.append(f"- `{where}`: {message}")
            more = f"\n- … e mais {len(errors) - 10} erro(s)" if len(errors) > 10 else ""
            return False, f"`{rel}` não passa no esquema:\n" + "\n".join(lines) + more
    return True, data


def _decision(kind: str, task: str, answer: Any, config: dict[str, Any] | None) -> dict[str, Any]:
    return {"tipo": "decisao", "interrupcao": kind, "tarefa": task, "resposta": answer, **authorship(config)}


def _step_entry(task: str, inst: str, res: dict[str, Any]) -> dict[str, Any]:
    c = res.get("counters") or {}
    return {"tipo": "tarefa", "tarefa": task, "instancia": inst, "resultado": res["outcome"], "detalhe": res.get("detail", "")[:500],
            "ativo_s": round(float(c.get("active_s") or 0), 1), "ferramentas": c.get("tool_calls", 0),
            "tokens": c.get("tokens") or {}, "retomadas": c.get("resumes", 0), "sessao": res.get("session")}


# --- nós ----------------------------------------------------------------------------------------------
class FlowNodes:
    def __init__(self, resolved: Resolved, deps: Any) -> None:
        self.resolved = resolved
        self.doc = resolved.template
        self.deps = deps
        self.located = {loc.task.name: loc for loc in self.doc.walk()}

    # --- contexto das expressões
    def instance(self, name: str, state: dict[str, Any]) -> str:
        iteration = state.get("iteration") or {}
        return name + "".join(f"@{iteration.get(b, 1)}" for b in self.located[name].enclosing)

    def context(self, state: dict[str, Any], name: str | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        tasks: dict[str, dict[str, Any]] = {}
        for task, value in (state.get("outputs") or {}).items():
            tasks.setdefault(task, {})["outputs"] = value
        for task, gate in (state.get("gates") or {}).items():
            tasks.setdefault(task, {}).update({"action": gate.get("action"), "fields": gate.get("fields") or {}})
        for task, n in (state.get("iteration") or {}).items():
            tasks.setdefault(task, {})["iterations"] = n
        ctx: dict[str, Any] = {"workflow": {"parameters": state.get("parameters") or {}}, "tasks": tasks}
        if name is not None and self.located[name].enclosing:
            ctx["loop"] = {"iteration": (state.get("iteration") or {}).get(self.located[name].enclosing[-1], 1)}
        if extra:
            ctx.update(extra)
        return ctx

    def after(self, nxt: str) -> Callable[[dict[str, Any]], str]:
        def route(state: dict[str, Any]) -> str:
            if state.get("estado_final"):
                return END_NODE
            if state.get("falha"):
                return FAILURE_NODE
            return nxt

        return route

    # --- provisionamento
    def provision(self, state: dict[str, Any], config=None) -> dict[str, Any]:
        run_id = state.get("run_id") or make_run_id(config)
        run_dir = (Path(self.deps.settings.runs_dir) / run_id).resolve()
        scope = None
        if self.doc.spec.sandbox.egress:
            scope = str(expr.render(self.doc.spec.sandbox.egress, self.context(state)))
        out: dict[str, Any] = {"run_id": run_id, "run_dir": str(run_dir), "scope": scope, "provisionado": True}
        try:
            sandbox = self.deps.provision(run_id, image=self.doc.spec.sandbox.image, agents=self.resolved.agents, scope=scope)
        except (sbx.SandboxError, OSError, RuntimeError) as exc:
            return {**out, "estado_final": FINAL_FAILED, "causa": f"provisionamento recusado: {exc}"}
        return {**out, "workspace": str(sandbox.workspace)}

    # --- uma instância de tarefa de agente (tarefa, agregação ou ramo de forEach)
    def run_instance(self, state: dict[str, Any], config: dict[str, Any] | None, *, spec: model.AgentTaskSpec,
                     inst: str, ctx: dict[str, Any], extra: str = "", attempt: int = 0, guidance: str | None = None,
                     mode: str | None = None) -> dict[str, Any]:
        run_id = state["run_id"]
        agent = self.resolved.agents[spec.ref]
        schema = spec.output.schema_ or (agent.spec.output.schema_ if agent.spec.output else None)
        rel = str(expr.render(spec.output.file, ctx))
        stop = should_stop_for(config)
        max_resumes = int(getattr(self.deps.settings, "max_resumes", 2))
        with self.deps.open(run_id, progress=_writer()) as (sandbox, driver):
            workspace = Path(sandbox.workspace).resolve()
            path = (workspace / rel).resolve()
            if workspace not in path.parents:
                return {"outcome": Outcome.ERROR.value, "detail": f"o arquivo de saída `{rel}` sai da pasta de trabalho",
                        "counters": {}, "session": None}
            session_file = Path(sandbox.run_dir) / "flow" / "sessions" / f"{inst}.json"
            if session_file.exists():
                session = json.loads(session_file.read_text())["session"]
            else:
                session = driver.create_session(f"run {run_id}: {inst}")
                session_file.parent.mkdir(parents=True, exist_ok=True)
                session_file.write_text(json.dumps({"session": session, "instancia": inst, "agente": spec.ref}))
            base = f"{run_id}:{inst}"
            footer = OUTPUT_LINE.format(file=rel)
            if attempt == 0:
                key = base
                body = str(expr.render(spec.prompt, ctx)) + extra
                if schema and rel.endswith(".json"):
                    body += ("\n\n---\nWrite the result as JSON that follows this JSON Schema. The task is checked by "
                             f"reading the file.\n```json\n{json.dumps(schema, ensure_ascii=False)}\n```")
                text = f"{body}\n\n{footer}"
                if not driver.already_sent(session, key):
                    path.unlink(missing_ok=True)
            else:
                key = f"{base}:tentativa{attempt}"
                if mode == "adjust":
                    previous = f"{rel}.previous"
                    if not driver.already_sent(session, key) and path.exists():
                        path.replace(path.with_name(path.name + ".previous"))
                    text = (f"Redo the task with this guidance from the operator:\n{guidance or '(no guidance)'}\n\n"
                            f"The previous result is in `{previous}`. {footer}")
                else:
                    text = ("Continue the task from where you stopped and finish it."
                            + (f"\nGuidance from the operator: {guidance}" if guidance else "") + f"\n\n{footer}")
            driver.send(session, key, text, agent=spec.ref)

            def check() -> CheckResult:
                ok, detail = read_output(path, rel, schema, state.get("scope"))
                return CheckResult(ok, "" if ok else str(detail))

            counters = StepCounters()
            expect, resumes = key, 0
            while True:
                result = driver.follow(inst, session, check=check, timeout_active_s=spec.timeout_seconds,
                                       counters=counters, expect_send_key=expect, should_stop=stop)
                if result.outcome is Outcome.INCOMPLETE and resumes < max_resumes:
                    resumes += 1
                    counters.resumes = resumes
                    expect = f"{key}:retomada{resumes}"
                    driver.send(session, expect, f"The result does not pass the check:\n{result.detail}\n\nFix it. {footer}",
                                agent=spec.ref)
                    continue
                break
        out = {"outcome": result.outcome.value, "detail": result.detail, "counters": counters.to_dict(), "session": session,
               "file": rel}
        if result.outcome is Outcome.COMPLETED:
            ok, value = read_output(path, rel, schema, state.get("scope"))
            if ok:
                out["output"] = value
            else:
                out.update(outcome=Outcome.INCOMPLETE.value, detail=str(value))
        elif result.outcome is Outcome.QUESTION:
            out.update(outcome=Outcome.ERROR.value, detail="o agente fez uma pergunta, mas fluxos não aceitam perguntas")
        return out

    # --- tarefa de agente e agregação
    def agent(self, name: str) -> Callable:
        task = self.located[name].task
        spec = task.agent_spec

        def node(state: dict[str, Any], config=None) -> dict[str, Any]:
            inst = self.instance(name, state)
            extra = ""
            if task.aggregate is not None:
                src = task.aggregate.from_
                value = (state.get("outputs") or {}).get(src, [])
                extra = (f"\n\n---\nOutputs of `{src}` ({len(value) if isinstance(value, list) else 1} item(s)):\n"
                         f"```json\n{json.dumps(value, ensure_ascii=False, indent=1)}\n```")
            try:
                res = self.run_instance(state, config, spec=spec, inst=inst, ctx=self.context(state, name), extra=extra,
                                        attempt=(state.get("attempts") or {}).get(inst, 0),
                                        guidance=(state.get("guidance") or {}).get(inst),
                                        mode=(state.get("modes") or {}).get(inst))
            except sbx.SandboxLost as exc:
                return {"estado_final": FINAL_FAILED, "causa": f"sandbox perdido: {exc}"}
            except (DriverError, sbx.SandboxError, OSError, expr.ExprError) as exc:
                res = {"outcome": Outcome.ERROR.value, "detail": f"{type(exc).__name__}: {exc}"[:500], "counters": {}}
            entry = _step_entry(name, inst, res)
            if res["outcome"] == Outcome.COMPLETED.value:
                return {"outputs": {name: res["output"]}, "historico": [entry], "falha": None, "tarefa": name}
            cause = "interrompida pelo operador" if res["outcome"] == Outcome.STOPPED.value else res["detail"]
            return {"falha": {"tarefa": name, "instancia": inst, "resultado": res["outcome"], "causa": cause,
                              "tentativa": (state.get("attempts") or {}).get(inst, 0)},
                    "historico": [entry], "tarefa": name}

        return node

    # --- decisão de falha de tarefa
    def task_failure(self, state: dict[str, Any], config=None) -> dict[str, Any]:
        f = state["falha"]
        payload = {"tipo": "falha_tarefa", "contexto": {"tarefa": f["tarefa"], "resultado": f["resultado"], "causa": f["causa"]},
                   "acoes": [action("retry", "Tentar de novo", [text_field("orientacao", "Orientação para o agente (opcional)",
                                                                           required=False)], response={"decisao": "retry"}),
                             action("abort", "Abortar o Run", response={"decisao": "abort"})],
                   "exemplo": {"decisao": "retry", "orientacao": "…"}}
        while True:
            answer = interrupt(payload)
            decision = answer.get("decisao") if isinstance(answer, dict) else None
            if decision in ("retry", "abort"):
                break
            payload = {**payload, "resposta_recusada": "responda com a ação retry ou abort"}
        entry = _decision("falha_tarefa", f["tarefa"], answer, config)
        if decision == "abort":
            return {"estado_final": FINAL_ABORTED, "causa": f"abortada depois da falha de `{f['tarefa']}`: {f['causa']}",
                    "falha": None, "historico": [entry]}
        inst = f["instancia"]
        return {"attempts": {inst: int(f.get("tentativa") or 0) + 1}, "guidance": {inst: str(answer.get("orientacao") or "")},
                "modes": {inst: "retry"}, "falha": None, "rota": {FAILURE_NODE: f["tarefa"]}, "historico": [entry]}

    def route_failure(self, state: dict[str, Any]) -> str:
        if state.get("estado_final"):
            return END_NODE
        return (state.get("rota") or {})[FAILURE_NODE]

    # --- portão
    def gate(self, name: str) -> Callable:
        gate = self.located[name].task.gate

        def field_view(f: model.GateField) -> dict[str, Any]:
            kind = {"text": "texto", "choice": "escolha", "boolean": "escolha"}[f.type]
            out = {"nome": f.name, "rotulo": f.label or f.name, "tipo": kind, "obrigatorio": f.required}
            if f.type == "choice":
                out["opcoes"] = list(f.options or [])
            if f.type == "boolean":
                out["opcoes"] = ["sim", "não"]
            return out

        def node(state: dict[str, Any], config=None) -> dict[str, Any]:
            context = expr.render_deep(gate.context, self.context(state, name))
            if state.get("scope"):
                context = {**context, "escopo_de_rede": self.deps.scope_summary(state["scope"])}
            acoes = [action(a.id, a.label or a.id, [field_view(f) for f in a.fields], response={"action": a.id})
                     for a in gate.actions]
            payload = {"tipo": "portao", "tarefa": name, "titulo": gate.title or name, "contexto": context, "acoes": acoes,
                       "exemplo": {"action": gate.actions[0].id}}
            by_id = {a.id: a for a in gate.actions}
            while True:
                answer = interrupt(payload)
                problem, chosen, fields = self._validate_gate(answer, by_id)
                if problem is None:
                    break
                payload = {**payload, "resposta_recusada": problem}
            entry = _decision("portao", name, answer, config)
            if chosen.effect == "reject":
                return {"estado_final": FINAL_REJECTED, "causa": f"rejeitada no portão `{name}`", "historico": [entry],
                        "gates": {name: {"action": chosen.id, "fields": fields}}}
            if isinstance(chosen.effect, model.Rerun):
                target = chosen.effect.rerun
                inst = self.instance(target, state)
                text = "\n".join(f"- {k}: {v}" for k, v in fields.items()) or "(sem campos)"
                return {"attempts": {inst: (state.get("attempts") or {}).get(inst, 0) + 1}, "guidance": {inst: text},
                        "modes": {inst: "adjust"}, "rota": {name: target}, "historico": [entry],
                        "gates": {name: {"action": chosen.id, "fields": fields}}}
            return {"rota": {name: "continue"}, "historico": [entry], "gates": {name: {"action": chosen.id, "fields": fields}}}

        return node

    @staticmethod
    def _validate_gate(answer: Any, by_id: dict[str, model.GateAction]) -> tuple[str | None, Any, dict[str, Any]]:
        if not isinstance(answer, dict) or answer.get("action") not in by_id:
            return f"responda com uma destas ações: {', '.join(by_id)}", None, {}
        chosen = by_id[answer["action"]]
        fields: dict[str, Any] = {}
        for f in chosen.fields:
            value = answer.get(f.name)
            if isinstance(value, list):
                value = value[0] if value else None
            if value in (None, ""):
                if f.required:
                    return f"o campo `{f.name}` é obrigatório na ação {chosen.id}", None, {}
                continue
            if f.type == "choice" and value not in (f.options or []):
                return f"`{value}` não é uma opção de `{f.name}`", None, {}
            if f.type == "boolean":
                if value not in ("sim", "não", True, False):
                    return f"`{f.name}` aceita sim ou não", None, {}
                value = value in ("sim", True)
            fields[f.name] = value
        return None, chosen, fields

    def route_gate(self, name: str, nxt: str) -> Callable[[dict[str, Any]], str]:
        def route(state: dict[str, Any]) -> str:
            if state.get("estado_final"):
                return END_NODE
            target = (state.get("rota") or {}).get(name)
            return nxt if target in (None, "continue") else target

        return route

    # --- forEach
    def fan(self, name: str) -> Callable:
        spec = self.located[name].task.for_each

        def node(state: dict[str, Any], config=None) -> dict[str, Any]:
            inst = self.instance(name, state)
            if inst in (state.get("foreach") or {}):
                return {}
            try:
                items = expr.render(spec.items, self.context(state, name))
            except expr.ExprError as exc:
                return {"estado_final": FINAL_FAILED, "causa": f"itens do forEach `{name}`: {exc}"}
            if not isinstance(items, list):
                return {"estado_final": FINAL_FAILED, "causa": f"os itens do forEach `{name}` não são uma lista"}
            return {"foreach": {inst: {"items": items}}, "branches": {inst: {}}, "tarefa": name}

        return node

    def route_fan(self, name: str) -> Callable[[dict[str, Any]], Any]:
        def route(state: dict[str, Any]) -> Any:
            if state.get("estado_final"):
                return END_NODE
            inst = self.instance(name, state)
            items = ((state.get("foreach") or {}).get(inst) or {}).get("items") or []
            done = (state.get("branches") or {}).get(inst) or {}
            pending = [i for i in range(len(items)) if (done.get(str(i)) or {}).get("status") not in ("concluido", "ignorado")]
            if not pending:
                return f"{name}.juncao"
            snapshot = {k: state.get(k) for k in ("run_id", "run_dir", "parameters", "outputs", "gates", "iteration", "scope")}
            return [Send(f"{name}.ramo", {**snapshot, "ramo": {"inst": inst, "index": i, "item": items[i],
                                                                "tentativa": (done.get(str(i)) or {}).get("tentativa", 0)}})
                    for i in pending]

        return route

    def branch(self, name: str) -> Callable:
        spec = self.located[name].task.for_each

        def node(state: dict[str, Any], config=None) -> dict[str, Any]:
            r = state["ramo"]
            inst = f"{r['inst']}#{r['index']}"
            thread_id = str((((config or {}).get("configurable") or {}).get("thread_id")) or state.get("run_id"))
            sem = semaphore(thread_id, r["inst"], spec.parallelism)
            with sem:
                try:
                    res = self.run_instance(state, config, spec=spec.agent, inst=inst,
                                            ctx=self.context(state, name, {spec.as_: r["item"]}),
                                            attempt=r["tentativa"], mode="retry" if r["tentativa"] else None)
                except (DriverError, sbx.SandboxError, OSError, expr.ExprError) as exc:
                    res = {"outcome": Outcome.ERROR.value, "detail": f"{type(exc).__name__}: {exc}"[:500], "counters": {}}
            status = {"concluida": "concluido", "interrompida": "interrompido"}.get(res["outcome"], "falhou")
            detail = "interrompida pelo operador" if status == "interrompido" else res.get("detail", "")
            entry = {"status": status, "resultado": res["outcome"], "detalhe": detail[:500], "item": r["item"],
                     "tentativa": r["tentativa"]}
            if status == "concluido":
                entry["output"] = res["output"]
            return {"branches": {r["inst"]: {str(r["index"]): entry}}, "historico": [_step_entry(name, inst, res)]}

        return node

    def join(self, name: str) -> Callable:
        def node(state: dict[str, Any], config=None) -> dict[str, Any]:
            inst = self.instance(name, state)
            items = ((state.get("foreach") or {}).get(inst) or {}).get("items") or []
            br = (state.get("branches") or {}).get(inst) or {}
            done = [i for i in range(len(items)) if (br.get(str(i)) or {}).get("status") == "concluido"]
            failed = [i for i in range(len(items)) if (br.get(str(i)) or {}).get("status") in ("falhou", "interrompido")]
            outputs = [br[str(i)]["output"] for i in done]
            if not failed:
                return {"outputs": {name: outputs}, "rota": {name: "continue"}}
            payload = {"tipo": "falha_ramos", "tarefa": name,
                       "contexto": {"tarefa": name, "resumo": f"{len(done)} de {len(items)} concluídos",
                                    "falhas": [{"item": items[i], "resultado": br[str(i)]["resultado"],
                                                "causa": br[str(i)]["detalhe"]} for i in failed]},
                       "acoes": [action("retry-failed", "Refazer os que falharam", response={"decisao": "retry-failed"}),
                                 action("continue-without", "Seguir sem os que falharam", response={"decisao": "continue-without"}),
                                 action("abort", "Abortar o Run", response={"decisao": "abort"})],
                       "exemplo": {"decisao": "continue-without"}}
            while True:
                answer = interrupt(payload)
                decision = answer.get("decisao") if isinstance(answer, dict) else None
                if decision in ("retry-failed", "continue-without", "abort"):
                    break
                payload = {**payload, "resposta_recusada": "responda com retry-failed, continue-without ou abort"}
            entry = _decision("falha_ramos", name, answer, config)
            if decision == "abort":
                return {"estado_final": FINAL_ABORTED, "causa": f"abortada depois da falha de ramos de `{name}`",
                        "historico": [entry]}
            if decision == "retry-failed":
                return {"branches": {inst: {str(i): {**br[str(i)], "status": "pendente", "tentativa": br[str(i)]["tentativa"] + 1}
                                            for i in failed}},
                        "rota": {name: "retry"}, "historico": [entry]}
            left_out = {"tipo": "ramos_ignorados", "tarefa": name, "instancia": inst,
                        "ramos": [{"item": items[i], "causa": br[str(i)]["detalhe"]} for i in failed]}
            return {"branches": {inst: {str(i): {**br[str(i)], "status": "ignorado"} for i in failed}},
                    "outputs": {name: outputs}, "rota": {name: "continue"}, "historico": [entry, left_out]}

        return node

    def route_join(self, name: str, nxt: str) -> Callable[[dict[str, Any]], str]:
        def route(state: dict[str, Any]) -> str:
            if state.get("estado_final"):
                return END_NODE
            return name if (state.get("rota") or {}).get(name) == "retry" else nxt

        return route

    # --- repeatUntil
    def loop_start(self, name: str) -> Callable:
        def node(state: dict[str, Any], config=None) -> dict[str, Any]:
            again = (state.get("rota") or {}).get(name) == "again"
            current = (state.get("iteration") or {}).get(name, 0)
            return {"iteration": {name: current + 1 if again else 1}, "rota": {name: "running"}, "tarefa": name}

        return node

    def loop_end(self, name: str) -> Callable:
        spec = self.located[name].task.repeat_until

        def node(state: dict[str, Any], config=None) -> dict[str, Any]:
            n = (state.get("iteration") or {}).get(name, 1)
            try:
                done = expr.condition(spec.condition, self.context(state, name))
            except expr.ExprError:
                done = False
            if done:
                return {"rota": {name: "done"}, "historico": [{"tipo": "repeticao", "bloco": name, "voltas": n,
                                                               "maximo_atingido": False}]}
            if n >= spec.max_iterations:
                return {"rota": {name: "done"}, "historico": [{"tipo": "repeticao", "bloco": name, "voltas": n,
                                                               "maximo_atingido": True}]}
            return {"rota": {name: "again"}}

        return node

    def route_loop(self, name: str, nxt: str) -> Callable[[dict[str, Any]], str]:
        def route(state: dict[str, Any]) -> str:
            if state.get("estado_final"):
                return END_NODE
            return name if (state.get("rota") or {}).get(name) == "again" else nxt

        return route

    # --- fim
    def finish(self, state: dict[str, Any], config=None) -> dict[str, Any]:
        run_id = state.get("run_id") or make_run_id(config)
        run_dir = Path(state.get("run_dir") or (Path(self.deps.settings.runs_dir) / run_id))
        if sbx.is_final(run_dir):
            return {}
        final = state.get("estado_final") or FINAL_DONE
        spend: dict[str, float] = {}
        notes = []
        record = None
        if state.get("provisionado"):
            try:
                record = getattr(self.deps, "egress_record", lambda _: None)(run_id)
            except Exception as exc:  # o relatório registra o que der
                notes.append(f"registro da saída não lido: {exc}")
            if record is not None:
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / "egress-registro.json").write_text(json.dumps(record, indent=2))
            try:
                spend = self.deps.spend(run_id, settled=True)
            except Exception as exc:  # o relatório registra o que der
                notes.append(f"gasto não lido: {exc}")
            try:
                self.deps.teardown(run_id)
            except Exception as exc:
                notes.append(f"remoção do sandbox falhou: {exc} (rode `factory cleanup`)")
        cause = "; ".join([state.get("causa") or "", *notes]).strip("; ")
        final_state = {**state, "run_id": run_id, "estado_final": final, "causa": cause, "registro_saida": record}
        path = write_flow_report(run_dir, final_state, self.resolved, spend)
        sbx.mark_final(run_dir, {"run_id": run_id, "estado_final": final, "causa": cause})
        thread_id = str((((config or {}).get("configurable") or {}).get("thread_id")) or "")
        if thread_id:
            forget_semaphores(thread_id)
        return {"estado_final": final, "causa": cause, "relatorio": str(path), "gasto": spend, "run_id": run_id}
