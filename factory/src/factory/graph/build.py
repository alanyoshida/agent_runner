"""Montagem do grafo da frente (design D2).

`graph` é o que o `langgraph dev` serve (langgraph.json). As dependências reais (Docker, OpenCode, LiteLLM)
são criadas só quando uma frente roda; importar este módulo não exige o gateway no ar.
"""

from __future__ import annotations

from typing import Any, Callable

from langgraph.graph import END, START, StateGraph

from factory.graph.deps import Deps, RealDeps
from factory.graph.nodes import PROPOSE_LIKE, make_nodes
from factory.graph.state import FrenteEntrada, FrenteEstado
from factory.review import MAX_ROUNDS


def _after(default: str | Callable[[dict[str, Any]], str]) -> Callable[[dict[str, Any]], str]:
    """Fim da frente e falha de etapa têm precedência sobre o caminho normal."""

    def route(state: dict[str, Any]) -> str:
        if state.get("estado_final"):
            return "encerrar"
        if state.get("falha"):
            return "humano_falha"
        return default(state) if callable(default) else default

    return route


def _after_follow(state: dict[str, Any]) -> str:
    return "produto_responder" if state.get("pergunta") else "commit"


def _after_commit(state: dict[str, Any]) -> str:
    return "produto_prerevisao" if state.get("etapa") in PROPOSE_LIKE else "trivial"


def _after_product(state: dict[str, Any]) -> str:
    answers = state.get("respostas_produto") or []
    return "dev_responder" if answers and all(a["action"] == "responder" for a in answers) else "humano_pergunta"


def _after_review(state: dict[str, Any]) -> str:
    verdict = state.get("veredito") or {}
    if verdict.get("result") == "aprovada":
        return "entregar"
    return "dev_preparar" if int(state.get("volta_revisao") or 0) < MAX_ROUNDS else "humano_revisao"


def build_graph(deps: Deps | None = None, *, checkpointer: Any = None):
    n = make_nodes(deps or RealDeps())
    g = StateGraph(FrenteEstado, input_schema=FrenteEntrada)
    for name, fn in n.items():
        g.add_node(name, fn)

    g.add_edge(START, "validar_entrada")
    g.add_conditional_edges("validar_entrada", _after("provisionar"), ["provisionar", "encerrar", "humano_falha"])
    g.add_conditional_edges("provisionar", _after("dev_preparar"), ["dev_preparar", "encerrar", "humano_falha"])
    g.add_conditional_edges("dev_preparar", _after("dev_enviar"), ["dev_enviar", "encerrar", "humano_falha"])
    g.add_conditional_edges("dev_enviar", _after("dev_acompanhar"), ["dev_acompanhar", "encerrar", "humano_falha"])
    g.add_conditional_edges("dev_acompanhar", _after(_after_follow),
                            ["produto_responder", "commit", "encerrar", "humano_falha"])
    g.add_conditional_edges("commit", _after_commit, ["produto_prerevisao", "trivial"])
    g.add_conditional_edges("produto_responder", _after_product, ["dev_responder", "humano_pergunta"])
    g.add_edge("humano_pergunta", "dev_responder")
    g.add_conditional_edges("dev_responder", _after("dev_acompanhar"), ["dev_acompanhar", "encerrar", "humano_falha"])
    g.add_edge("produto_prerevisao", "humano_specs")
    g.add_conditional_edges("humano_specs", lambda s: s["proximo"], ["dev_preparar", "encerrar"])
    g.add_conditional_edges("trivial", _after("revisor_preparar"), ["revisor_preparar", "encerrar", "humano_falha"])
    g.add_conditional_edges("revisor_preparar", _after("revisor_enviar"), ["revisor_enviar", "encerrar", "humano_falha"])
    g.add_conditional_edges("revisor_enviar", _after("revisor_acompanhar"), ["revisor_acompanhar", "encerrar", "humano_falha"])
    g.add_conditional_edges("revisor_acompanhar", _after(_after_review),
                            ["entregar", "dev_preparar", "humano_revisao", "encerrar", "humano_falha"])
    g.add_conditional_edges("humano_revisao", lambda s: s["proximo"], ["entregar", "dev_preparar", "encerrar"])
    g.add_conditional_edges("humano_falha", lambda s: s["proximo"], ["dev_preparar", "revisor_preparar", "encerrar"])
    g.add_edge("entregar", "encerrar")
    g.add_edge("encerrar", END)
    return g.compile(checkpointer=checkpointer)


graph = build_graph()
