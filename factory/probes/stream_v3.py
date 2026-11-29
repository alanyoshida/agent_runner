"""Tarefa 1.1 (change add-run-server-and-panel): o que `stream_events(version="v3")` entrega para a frente.

Roda o grafo da frente com as dependências falsas dos testes (sem Docker e sem tokens), de forma
síncrona numa thread, até a aprovação das specs, e depois retoma com "aprovar" até a revisão esgotar
o roteiro. Compara a forma A do design D3 (`stream_events(version="v3")`) com a forma B
(`stream(stream_mode=[...])`).

    uv run --project factory python factory/probes/stream_v3.py
"""

from __future__ import annotations

import collections
import json
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.stream import CustomTransformer, TasksTransformer  # noqa: E402
from langgraph.types import Command  # noqa: E402

import graph_support as gs  # noqa: E402
from factory.config import FIXTURES_DIR  # noqa: E402
from factory.graph.build import build_graph  # noqa: E402


def entrada(repo: Path) -> dict:
    return {"item": (FIXTURES_DIR / "item.md").read_text(), "resumo_decisoes": "", "repositorio": str(repo)}


def roteiro() -> gs.FakeServer:
    return gs.FakeServer(script={
        "propose": [("ok", gs.proposes)],
        "apply": [("ok", gs.applies)],
        "revisao": [("text", gs.verdict_text("aprovada"))],
    })


def resumir(event: dict) -> str:
    p = event.get("params") or {}
    data = p.get("data")
    ns = "/".join(p.get("namespace") or ()) or "(raiz)"
    extra = ""
    if event["method"] == "tasks" and isinstance(data, dict):
        fim = "result" in data or "error" in data
        extra = f"{'fim   ' if fim else 'inicio'} {data.get('name')}"
        if data.get("interrupts"):
            extra += f"  interrupts={[getattr(i, 'id', None) for i in data['interrupts']]}"
    elif event["method"] == "custom":
        extra = json.dumps(data, ensure_ascii=False)[:90]
    elif event["method"] == "lifecycle":
        extra = json.dumps(data, ensure_ascii=False, default=str)[:120]
    elif event["method"] == "values":
        extra = f"chaves={len(data or {})}"
        if p.get("interrupts"):
            extra += f"  interrupts={[(getattr(i, 'id', None), (getattr(i, 'value', None) or {}).get('tipo')) for i in p['interrupts']]}"
    return f"seq={event.get('seq')!s:>3} {event['method']:<10} ns={ns:<8} {extra}"


def forma_a(graph, inp, config, titulo: str) -> list[dict]:
    """`stream_events(version="v3")` com os transformadores embutidos de tasks e custom."""
    events: list[dict] = []
    box: dict = {}

    def run() -> None:
        stream = graph.stream_events(inp, config, version="v3", transformers=[TasksTransformer, CustomTransformer])
        for event in stream:
            events.append(event)
        box["interrupted"], box["interrupts"] = stream.interrupted, stream.interrupts

    t = threading.Thread(target=run)
    t.start()
    t.join(120)
    assert not t.is_alive(), "a execução não terminou"
    print(f"\n=== forma A: {titulo} ({len(events)} eventos) ===")
    for e in events:
        if e["method"] != "values" or (e.get("params") or {}).get("interrupts"):
            print(" ", resumir(e))
    print("  métodos:", dict(collections.Counter(e["method"] for e in events)))
    print("  interrupted:", box["interrupted"], "| interrupts:",
          [(getattr(i, "id", None), (getattr(i, "value", None) or {}).get("tipo")) for i in box["interrupts"]])
    print("  seq crescente e sem lacuna:", [e.get("seq") for e in events] == list(range(events[0]["seq"], events[0]["seq"] + len(events))))
    return events


def forma_b(graph, inp, config, titulo: str) -> list[tuple]:
    """`stream(stream_mode=[...])`: a API estável, com o envelope por nossa conta."""
    parts = list(graph.stream(inp, config, stream_mode=["tasks", "custom", "values"]))
    print(f"\n=== forma B: {titulo} ({len(parts)} partes) ===")
    for mode, data in parts:
        if mode == "tasks":
            fim = "result" in data or "error" in data
            print(f"  tasks  {'fim   ' if fim else 'inicio'} {data.get('name')}"
                  + (f"  interrupts={[getattr(i, 'id', None) for i in data.get('interrupts') or []]}" if data.get("interrupts") else ""))
        elif mode == "custom":
            print("  custom", json.dumps(data, ensure_ascii=False)[:90])
        elif "__interrupt__" in data:
            print("  values __interrupt__", [(i.id, i.value.get("tipo")) for i in data["__interrupt__"]])
    return parts


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="probe-stream-") as tmp:
        tmp_path = Path(tmp)
        repo = gs.make_target(tmp_path)

        # forma A
        graph = build_graph(gs.FakeDeps(roteiro(), tmp_path / "runs-a"), checkpointer=InMemorySaver())
        cfg = {"configurable": {"thread_id": "probe-a"}}
        forma_a(graph, entrada(repo), cfg, "do início até a aprovação das specs")
        state = graph.get_state(cfg)
        print("  get_state: next =", state.next, "| interrupts =", [(i.id, i.value.get("tipo")) for i in state.interrupts])
        acoes = state.interrupts[0].id
        forma_a(graph, Command(resume={acoes: {"decisao": "aprovar"}}), cfg, "depois de aprovar (resposta por id da interrupção)")
        print("  estado final:", graph.get_state(cfg).values.get("estado_final"))

        # forma B
        graph = build_graph(gs.FakeDeps(roteiro(), tmp_path / "runs-b"), checkpointer=InMemorySaver())
        cfg = {"configurable": {"thread_id": "probe-b"}}
        forma_b(graph, entrada(repo), cfg, "do início até a aprovação das specs")
        forma_b(graph, Command(resume={"decisao": "aprovar"}), cfg, "depois de aprovar")
        print("  estado final:", graph.get_state(cfg).values.get("estado_final"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
