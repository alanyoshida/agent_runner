"""Tradução da execução do grafo em eventos do Agent Protocol (design D3, forma B).

O grafo roda por `stream(stream_mode=["tasks", "custom", "values"])`, a API estável do LangGraph, com
`durability="sync"` (D6). Este módulo é o único que conhece essa forma: o resto do servidor só vê eventos
`{"method", "params"}` dos canais `lifecycle`, `tasks` e `custom`. Trocar por `stream_events(version="v3")`
quando ele entregar início e fim de nó é mudar só aqui.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator


class RunTimeout(RuntimeError):
    pass


def now_ms() -> int:
    return int(time.time() * 1000)


def event(method: str, data: dict[str, Any]) -> dict[str, Any]:
    """Evento sem número de sequência; quem grava atribui o `seq` (`Store.append_event`)."""
    return {"method": method, "params": {"namespace": [], "timestamp": now_ms(), "data": data}}


@dataclass
class RunResult:
    status: str  # completed | interrupted | failed
    values: dict[str, Any] = field(default_factory=dict)
    interrupts: list[dict[str, Any]] = field(default_factory=list)  # {"interrupt_id", "payload"}
    error: str | None = None


class RunStream:
    """Itera os eventos de uma execução. O último evento é o `lifecycle` final, e `result` já está preenchido
    quando ele sai. Exceções dos nós viram o resultado "failed"; só `BaseException` atravessa."""

    def __init__(self, graph: Any, graph_input: Any, config: dict[str, Any], *, run_id: str,
                 on_values: Callable[[dict[str, Any]], None] | None = None, timeout_s: float | None = None) -> None:
        self.graph, self.graph_input, self.config, self.run_id = graph, graph_input, config, run_id
        self.on_values = on_values
        self.timeout_s = timeout_s
        self.result: RunResult | None = None

    def __iter__(self) -> Iterator[dict[str, Any]]:
        started = time.monotonic()
        values: dict[str, Any] = {}
        yield event("lifecycle", {"event": "running", "run_id": self.run_id})
        try:
            for mode, chunk in self.graph.stream(self.graph_input, self.config,
                                                 stream_mode=["tasks", "custom", "values"], durability="sync"):
                if self.timeout_s is not None and time.monotonic() - started > self.timeout_s:
                    raise RunTimeout(f"limite de {self.timeout_s / 3600:.0f} horas de execução")
                if mode == "tasks":
                    yield event("tasks", task_data(chunk))
                elif mode == "custom":
                    yield event("custom", chunk if isinstance(chunk, dict) else {"valor": chunk})
                elif mode == "values" and isinstance(chunk, dict):
                    values = {k: v for k, v in chunk.items() if k != "__interrupt__"}
                    if self.on_values:
                        self.on_values(values)
            state = self.graph.get_state(self.config)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:2000]
            self.result = RunResult("failed", values, error=error)
            yield event("lifecycle", {"event": "failed", "run_id": self.run_id, "error": error})
            return
        interrupts = [{"interrupt_id": i.id, "payload": i.value} for task in state.tasks for i in task.interrupts]
        status = "interrupted" if interrupts else "completed"
        self.result = RunResult(status, dict(state.values or values), interrupts)
        yield event("lifecycle", {"event": status, "run_id": self.run_id})


def task_data(chunk: dict[str, Any]) -> dict[str, Any]:
    """Início ou fim de um nó. A entrada e o resultado do nó ficam de fora: o estado é lido por `state.get`."""
    if "triggers" in chunk:  # início
        return {"event": "start", "id": chunk.get("id"), "name": chunk.get("name")}
    error = chunk.get("error")
    return {"event": "result", "id": chunk.get("id"), "name": chunk.get("name"),
            "error": str(error)[:2000] if error else None,
            "interrupts": [i.get("id") if isinstance(i, dict) else getattr(i, "id", None)
                           for i in chunk.get("interrupts") or []]}
