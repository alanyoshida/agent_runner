"""Grafos que o servidor serve. Hoje, só a frente da fábrica de software.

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

    def describe(self) -> dict[str, Any]:
        return {"agent_id": self.agent_id, "name": self.name, "description": self.description,
                "metadata": {"protocol_version": PROTOCOL_VERSION, "step_nodes": list(self.step_nodes)},
                "capabilities": {"commands": ["run.start", "input.respond", "state.get"],
                                 "channels": ["lifecycle", "tasks", "custom", "input"],
                                 "unsupported": UNSUPPORTED}}

    def structure(self) -> dict[str, Any]:
        """Nós e arestas do grafo compilado, para o desenho."""
        drawable = self.graph.get_graph()
        nodes = [{"id": n, "kind": "start" if n == "__start__" else "end" if n == "__end__" else
                  "human" if n.startswith("humano_") else "step" if n in self.step_nodes else "node"}
                 for n in drawable.nodes]
        edges = [{"source": e.source, "target": e.target, "conditional": bool(e.conditional)} for e in drawable.edges]
        return {"agent_id": self.agent_id, "nodes": nodes, "edges": edges}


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
