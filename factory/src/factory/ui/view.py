"""Visões da interface montadas a partir do `langgraph dev` (design D4).

Funções puras: recebem as respostas da API e devolvem o que a SPA mostra. A SPA não conhece nomes de nós.
"""

from __future__ import annotations

import re
from typing import Any

# Estados de um nó no grafo da frente.
NOT_VISITED, VISITED, RUNNING, PAUSED, FINAL, ERROR = "nao_visitado", "visitado", "em_execucao", "em_pausa", "final", "erro"
# Estados de uma frente na lista.
F_RUNNING, F_PAUSED, F_ENDED, F_ERROR = "em_andamento", "em_pausa", "encerrada", "erro"

_ROLE_PREFIXES = (("dev_", "dev"), ("revisor_", "revisor"), ("produto_", "produto"), ("humano_", "humano"))
SPECIAL = {"__start__", "__end__"}


def node_role(name: str) -> str:
    for prefix, role in _ROLE_PREFIXES:
        if name.startswith(prefix):
            return role
    return "sistema"


def graph_view(graph: dict[str, Any]) -> dict[str, Any]:
    nodes = [{"id": n["id"], "papel": node_role(n["id"]) if n["id"] not in SPECIAL else "sistema"} for n in graph.get("nodes", [])]
    edges = [{"origem": e["source"], "destino": e["target"], "condicional": bool(e.get("conditional"))}
             for e in graph.get("edges", [])]
    return {"nos": nodes, "arestas": edges}


def pending_interrupt(state: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    """(nó, valor) da primeira interrupção pendente, ou (None, None)."""
    for task in state.get("tasks") or []:
        for intr in task.get("interrupts") or []:
            return task.get("name"), intr.get("value")
    return None, None


def pending_interrupt_id(state: dict[str, Any]) -> str | None:
    """Identificador da interrupção pendente: muda a cada nova pausa, mesmo de conteúdo igual."""
    for task in state.get("tasks") or []:
        for intr in task.get("interrupts") or []:
            return intr.get("id")
    return None


def node_states(graph: dict[str, Any], history: list[dict[str, Any]], state: dict[str, Any], status: str) -> dict[str, str]:
    """Estado de cada nó: visitados pelo histórico; o `next` atual conforme o status da thread."""
    names = [n["id"] for n in graph.get("nodes", [])]
    out = {n: NOT_VISITED for n in names}
    if history:
        out["__start__"] = VISITED
    current = set(state.get("next") or [])
    # histórico vem do mais novo para o mais antigo; o `next` de um checkpoint antigo já rodou.
    for cp in history[1:]:
        for n in cp.get("next") or []:
            if n in out:
                out[n] = VISITED
    paused_node, _ = pending_interrupt(state)
    values = state.get("values") or {}
    if status == "interrupted" or paused_node:
        for n in current:
            out[n] = PAUSED if n == paused_node else RUNNING
    elif status == "busy":
        for n in current:
            out[n] = RUNNING
    elif status == "error":
        for n in current:
            out[n] = ERROR
    if values.get("estado_final") and not current:
        for n in ("encerrar", "__end__"):
            if n in out:
                out[n] = FINAL
    return out


def _item_title(values: dict[str, Any]) -> str:
    data = values.get("item_dados") or {}
    if data.get("title"):
        return data["title"]
    m = re.search(r"^title:\s*(.+)$", values.get("item") or "", re.M)
    return m.group(1).strip() if m else "(sem título)"


def front_status(thread_status: str, values: dict[str, Any], interrupt: dict[str, Any] | None) -> str:
    if interrupt:
        return F_PAUSED
    if thread_status == "error":
        return F_ERROR
    if values.get("estado_final") and thread_status != "busy":
        return F_ENDED
    return F_RUNNING


def _first_interrupt_of_thread(thread: dict[str, Any]) -> dict[str, Any] | None:
    for items in (thread.get("interrupts") or {}).values():
        for intr in items or []:
            return intr.get("value")
    return None


def front_summary(thread: dict[str, Any]) -> dict[str, Any]:
    values = thread.get("values") or {}
    interrupt = _first_interrupt_of_thread(thread)
    gasto = values.get("gasto") or {}
    return {
        "thread_id": thread["thread_id"],
        "run_id": values.get("run_id"),
        "titulo": _item_title(values),
        "item_id": (values.get("item_dados") or {}).get("id"),
        "estado": front_status(thread.get("status", ""), values, interrupt),
        "pausa": (interrupt or {}).get("tipo"),
        "estado_final": values.get("estado_final"),
        "etapa": values.get("etapa"),
        "gasto_usd": round(sum(v for v in gasto.values() if isinstance(v, (int, float))), 6),
        "atualizada_em": thread.get("updated_at"),
    }


def front_detail(thread: dict[str, Any], state: dict[str, Any], history: list[dict[str, Any]],
                 graph: dict[str, Any]) -> dict[str, Any]:
    values = state.get("values") or thread.get("values") or {}
    node, interrupt = pending_interrupt(state)
    summary = front_summary({**thread, "values": values})
    summary["estado"] = front_status(thread.get("status", ""), values, interrupt)
    summary["pausa"] = (interrupt or {}).get("tipo")
    return {
        **summary,
        "causa": values.get("causa", ""),
        "change": values.get("change"),
        "branch": values.get("branch"),
        "repositorio": values.get("repo") or values.get("repositorio"),
        "volta_revisao": values.get("volta_revisao") or 0,
        "gasto": values.get("gasto") or {},
        "erro": thread.get("error") if thread.get("status") == "error" else None,
        "interrupcao": {"no": node, "id": pending_interrupt_id(state), **interrupt} if interrupt else None,
        "nos": node_states(graph, history, state, thread.get("status", "")),
        "sessoes": {
            "dev": values.get("sessao_dev"),
            "revisor": [s["volta"] for s in values.get("sessoes_revisor") or []],
        },
        "progresso": values.get("contadores") or {},
    }
