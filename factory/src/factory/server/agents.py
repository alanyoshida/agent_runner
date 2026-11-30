"""Grafos que o servidor serve: a frente da fábrica de software, em código, e os templates de fluxo do catálogo.

O que é específico de um grafo fica aqui: como validar a entrada do `run.start`, o que mostrar nas listas,
qual é o estado final e onde está o relatório. O executor, o registro de eventos e a API não conhecem os
campos da frente.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from factory.server.repos import Repos
from factory.server.store import StoreError

PROTOCOL_VERSION = "0.1.6"
UNSUPPORTED = ["store", "runs sem thread", "WebSocket", "canal messages", "canal values", "canal updates",
               "canal tools", "canal checkpoints", "input.inject", "subscription.*", "agent.getTree",
               "state.listCheckpoints", "state.fork", "cópia de thread", "config e metadata por execução"]


@dataclass(frozen=True)
class Agent:
    agent_id: str
    name: str
    description: str
    graph: Any
    # Valida a entrada do run.start e devolve (entrada do grafo, resumo inicial para as listas).
    prepare_input: Callable[[Any, Repos], tuple[dict[str, Any], dict[str, Any]]]
    summarize: Callable[[dict[str, Any]], dict[str, Any]]
    final_state: Callable[[dict[str, Any]], str | None]
    report_path: Callable[[dict[str, Any]], Path | None]
    step_nodes: tuple[str, ...] = ()  # nós em que há uma etapa do agente para interromper
    flow: dict[str, Any] | None = None  # para um template: {"version", "parameters", "tasks", "kinds"}

    def describe(self) -> dict[str, Any]:
        metadata: dict[str, Any] = {"protocol_version": PROTOCOL_VERSION, "step_nodes": list(self.step_nodes)}
        if self.flow is not None:
            metadata.update(kind="flow", version=self.flow["version"], parameters=self.flow["parameters"])
        else:
            metadata["kind"] = "code"
        return {"agent_id": self.agent_id, "name": self.name, "description": self.description,
                "metadata": metadata,
                "capabilities": {"commands": ["run.start", "input.respond", "state.get"],
                                 "channels": ["lifecycle", "tasks", "custom", "input"],
                                 "unsupported": UNSUPPORTED}}

    def structure(self) -> dict[str, Any]:
        """Nós e arestas do grafo compilado, para o desenho. Num template, cada nó diz de que tarefa vem."""
        drawable = self.graph.get_graph()
        kinds = (self.flow or {}).get("kinds") or {}
        nodes = []
        for n in drawable.nodes:
            kind = ("start" if n == "__start__" else "end" if n == "__end__" else kinds.get(n) or
                    ("human" if n.startswith("humano_") else "step" if n in self.step_nodes else "node"))
            node: dict[str, Any] = {"id": n, "kind": kind}
            if self.flow is not None:
                task = n.split(".")[0]
                if task in self.flow["task_kinds"]:
                    node.update(task=task, task_kind=self.flow["task_kinds"][task])
            nodes.append(node)
        edges = [{"source": e.source, "target": e.target, "conditional": bool(e.conditional)} for e in drawable.edges]
        out: dict[str, Any] = {"agent_id": self.agent_id, "nodes": nodes, "edges": edges}
        if self.flow is not None:
            out.update(version=self.flow["version"], tasks=self.flow["tasks"])
        return out


# --- frente -------------------------------------------------------------------------------------
def _frente_input(raw: Any, repos: Repos) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(raw, dict):
        raise StoreError("a entrada da frente é um objeto com `item`, `resumo_decisoes` e `repositorio`")
    unknown = sorted(set(raw) - {"item", "resumo_decisoes", "repositorio"})
    if unknown:
        raise StoreError(f"campo desconhecido na entrada da frente: {', '.join(unknown)}")
    item, summary = raw.get("item"), raw.get("resumo_decisoes", "")
    if not isinstance(item, str) or not item.strip():
        raise StoreError("`item` é obrigatório: o item de roadmap em Markdown, com front matter")
    if not isinstance(summary, str):
        raise StoreError("`resumo_decisoes` precisa ser texto")
    path = repos.resolve(raw.get("repositorio"))  # recusa caminho livre e nome desconhecido antes de qualquer efeito
    return ({"item": item, "resumo_decisoes": summary, "repositorio": str(path)},
            {"repositorio": raw["repositorio"].strip()})


def _frente_summary(values: dict[str, Any]) -> dict[str, Any]:
    item = values.get("item_dados") or {}
    spend = values.get("gasto") or {}
    out = {"titulo": item.get("title"), "item_id": item.get("id"), "run_id": values.get("run_id"),
           "etapa": values.get("etapa"), "change": values.get("change"), "branch": values.get("branch"),
           "gasto_usd": spend, "gasto_total_usd": round(sum(float(v) for v in spend.values()), 6) if spend else None,
           "estado_final": values.get("estado_final"), "causa": values.get("causa")}
    return {k: v for k, v in out.items() if v not in (None, "", {})}


def _frente_report(values: dict[str, Any]) -> Path | None:
    # O caminho vem do estado gravado pela própria frente, nunca do cliente; o nome do arquivo é fixo.
    run_dir = values.get("run_dir")
    return Path(run_dir) / "report.md" if run_dir and values.get("estado_final") else None


def frente_agent(*, checkpointer: Any, deps: Any = None) -> Agent:
    from factory.graph.build import build_graph

    return Agent(
        agent_id="frente",
        name="Frente de trabalho",
        description="Um item de roadmap, de propose a revisão: propose, aprovação das specs, apply, revisão e entrega.",
        graph=build_graph(deps, checkpointer=checkpointer),
        prepare_input=_frente_input,
        summarize=_frente_summary,
        final_state=lambda values: values.get("estado_final") or None,
        report_path=_frente_report,
        step_nodes=("dev_acompanhar", "revisor_acompanhar"),
    )


# --- templates de fluxo ---------------------------------------------------------------------------
def _flow_summary(name: str, version: int) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def summarize(values: dict[str, Any]) -> dict[str, Any]:
        spend = values.get("gasto") or {}
        out = {"titulo": name, "template": name, "versao": version, "run_id": values.get("run_id"),
               "etapa": values.get("tarefa"), "escopo": values.get("scope"), "gasto_usd": spend,
               "gasto_total_usd": round(sum(float(v) for v in spend.values()), 6) if spend else None,
               "estado_final": values.get("estado_final"), "causa": values.get("causa")}
        return {k: v for k, v in out.items() if v not in (None, "", {})}

    return summarize


def _not_for_flows(raw: Any, repos: Repos) -> tuple[dict[str, Any], dict[str, Any]]:
    raise StoreError("um template de fluxo é iniciado pelo catálogo (AgentRegistry.start_flow)")


def flow_agent(resolved: Any, *, checkpointer: Any, deps: Any) -> Agent:
    from factory.flows.compile import compile_flow, node_kinds, step_nodes

    doc = resolved.template
    tasks = [{"name": loc.task.name, "kind": loc.task.kind, "dependencies": loc.task.dependencies,
              "block": loc.block} for loc in doc.walk()]
    params = [{"name": p.name, "type": p.type, "required": p.required, "default": p.default, "description": p.description}
              for p in doc.spec.arguments.parameters]
    return Agent(
        agent_id=doc.metadata.name,
        name=doc.metadata.name,
        description=doc.metadata.description,
        graph=compile_flow(resolved, deps, checkpointer=checkpointer),
        prepare_input=_not_for_flows,
        summarize=_flow_summary(doc.metadata.name, resolved.version),
        final_state=lambda values: values.get("estado_final") or None,
        report_path=_frente_report,
        step_nodes=step_nodes(doc),
        flow={"version": resolved.version, "parameters": params, "tasks": tasks, "kinds": node_kinds(doc),
              "task_kinds": {t["name"]: t["kind"] for t in tasks}, "agent_versions": resolved.agent_versions},
    )


class AgentRegistry:
    """Os agentes servidos: os de código (a frente) e um por template do catálogo, na versão atual.

    Uma thread de fluxo usa sempre a versão do template e as versões dos agentes congeladas quando ela começou
    (`for_thread`); o grafo de cada combinação é compilado uma vez e guardado.
    """

    def __init__(self, static: dict[str, Agent], *, catalog: Any = None, checkpointer: Any = None,
                 flow_deps: Any = None) -> None:
        import threading

        self._static = dict(static)
        self._catalog, self._checkpointer, self._deps = catalog, checkpointer, flow_deps
        self._cache: dict[tuple, Agent] = {}
        self._lock = threading.Lock()

    @property
    def catalog(self) -> Any:
        return self._catalog

    @property
    def flow_deps(self) -> Any:
        return self._deps

    def _templates(self) -> list[str]:
        if self._catalog is None:
            return []
        return [t["name"] for t in self._catalog.list("FlowTemplate") if t["name"] not in self._static]

    def __contains__(self, agent_id: object) -> bool:
        if not isinstance(agent_id, str):
            return False
        return agent_id in self._static or (self._catalog is not None and self._catalog.exists("FlowTemplate", agent_id))

    def __iter__(self):
        return iter([*self._static, *self._templates()])

    def keys(self) -> list[str]:
        return list(self)

    def values(self) -> list[Agent]:
        return [self[n] for n in self]

    def __getitem__(self, agent_id: str) -> Agent:
        agent = self.get(agent_id)
        if agent is None:
            raise KeyError(agent_id)
        return agent

    def get(self, agent_id: str, default: Any = None) -> Agent | None:
        if agent_id in self._static:
            return self._static[agent_id]
        if self._catalog is None or not self._catalog.exists("FlowTemplate", agent_id):
            return default
        return self.version(agent_id, self._catalog.get("FlowTemplate", agent_id)["version"])

    def is_flow(self, agent_id: str) -> bool:
        return agent_id not in self._static and agent_id in self

    def version(self, name: str, version: int, agent_versions: dict[str, int] | None = None) -> Agent:
        resolved = self._catalog.resolve(name, version, agent_versions)
        key = (name, version, tuple(sorted(resolved.agent_versions.items())))
        with self._lock:
            if key not in self._cache:
                self._cache[key] = flow_agent(resolved, checkpointer=self._checkpointer, deps=self._deps)
            return self._cache[key]

    def for_thread(self, thread_id: str, agent_id: str) -> Agent | None:
        if agent_id in self._static:
            return self._static[agent_id]
        if self._catalog is None:
            return None
        binding = self._catalog.binding(thread_id)
        if binding is None:
            return self.get(agent_id)
        return self.version(binding.template, binding.template_version, binding.agent_versions)
