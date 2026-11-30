"""Tarefa 1.1 (change add-declarative-flows): `Send` com `max_concurrency` e retomada depois de uma queda.

Um grafo mínimo distribui 4 ramos por `Send`, com `max_concurrency=2` e `durability="sync"` sobre Postgres.
O processo A morre (`os._exit`) com o ramo 0 concluído e os ramos 1 e 2 em andamento. O processo B chama o
grafo sem entrada nova. Esperado: nunca mais de 2 ramos ao mesmo tempo, o ramo 0 não volta a rodar e os
outros terminam.

Cada ramo registra início e fim num arquivo (sobrevive à morte do processo). Precisa de um Postgres
descartável:

    docker run -d --rm --name orcfactory-probe-pg -e POSTGRES_PASSWORD=probe -p 127.0.0.1:54329:5432 postgres:17-alpine
    uv run --project factory --with langgraph-checkpoint-postgres --with 'psycopg[binary]' \
        python factory/probes/send_resume.py
    docker rm -f orcfactory-probe-pg
"""

from __future__ import annotations

import json
import operator
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

DB = os.environ.get("PROBE_PG", "postgresql://postgres:probe@127.0.0.1:54329/postgres")
DURATION = {0: 0.3, 1: 3.0, 2: 3.0, 3: 1.0}
# "max_concurrency": limite pela configuração do LangGraph; "semaphore": semáforo do processo dentro do ramo
MODE = os.environ.get("PROBE_MODE", "max_concurrency")
LIMIT = threading.BoundedSemaphore(2)


def merge(a: dict, b: dict) -> dict:
    return {**(a or {}), **(b or {})}


class State(TypedDict, total=False):
    items: list[int]
    results: Annotated[dict, merge]
    joined: list[int]
    log: Annotated[list, operator.add]


def build(log_path: Path):
    def record(kind: str, i: int) -> None:
        with log_path.open("a") as f:
            f.write(json.dumps({"t": time.time(), "kind": kind, "i": i, "pid": os.getpid()}) + "\n")

    def fan(state: State):
        return [Send("branch", {"i": i}) for i in state["items"]]

    def branch(payload: dict):
        i = payload["i"]
        if MODE == "semaphore":
            LIMIT.acquire()
        try:
            record("start", i)
            time.sleep(DURATION[i])
            record("end", i)
        finally:
            if MODE == "semaphore":
                LIMIT.release()
        return {"results": {str(i): f"ok-{i}"}}

    def join(state: State):
        return {"joined": sorted(int(k) for k in state.get("results", {}))}

    g = StateGraph(State)
    g.add_node("prep", lambda s: {})
    g.add_node("branch", branch)
    g.add_node("join", join)
    g.add_edge(START, "prep")
    g.add_conditional_edges("prep", fan, ["branch"])
    g.add_edge("branch", "join")
    g.add_edge("join", END)
    return g


def run(role: str, thread: str, log_path: Path) -> None:
    with PostgresSaver.from_conn_string(DB) as saver:
        saver.setup()
        graph = build(log_path).compile(checkpointer=saver)
        config = {"configurable": {"thread_id": thread}}
        if MODE == "max_concurrency":
            config["max_concurrency"] = 2
        if role == "A":
            def killer():
                # morre quando o ramo 0 terminou e os ramos 1 e 2 estão em andamento
                while True:
                    lines = [json.loads(x) for x in log_path.read_text().splitlines()] if log_path.exists() else []
                    started = {e["i"] for e in lines if e["kind"] == "start"}
                    ended = {e["i"] for e in lines if e["kind"] == "end"}
                    if 0 in ended and {1, 2} <= started:
                        time.sleep(0.3)
                        os._exit(42)
                    time.sleep(0.05)

            threading.Thread(target=killer, daemon=True).start()
            for _ in graph.stream({"items": [0, 1, 2, 3]}, config, durability="sync"):
                pass
        else:
            out = None
            for chunk in graph.stream(None, config, stream_mode="values", durability="sync"):
                out = chunk
            print(json.dumps({"final": out}, default=str))


def max_concurrency(events: list[dict]) -> int:
    active, peak = set(), 0
    open_by_pid: dict[tuple[int, int], bool] = {}
    for e in sorted(events, key=lambda e: e["t"]):
        key = (e["pid"], e["i"])
        if e["kind"] == "start":
            open_by_pid[key] = True
            active.add(key)
        else:
            active.discard(key)
        peak = max(peak, len(active))
    return peak


def main() -> None:
    if len(sys.argv) == 4:
        run(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
        return
    work = Path(tempfile.mkdtemp(prefix="send-resume-"))
    log_path = work / "log.jsonl"
    thread = f"probe-{uuid.uuid4().hex[:8]}"
    me = [sys.executable, __file__]
    a = subprocess.run([*me, "A", thread, str(log_path)], capture_output=True, text=True, timeout=60)
    events_a = [json.loads(x) for x in log_path.read_text().splitlines()]
    pid_a = {e["pid"] for e in events_a}
    b = subprocess.run([*me, "B", thread, str(log_path)], capture_output=True, text=True, timeout=60)
    events = [json.loads(x) for x in log_path.read_text().splitlines()]
    events_b = [e for e in events if e["pid"] not in pid_a]
    final = json.loads(b.stdout.strip().splitlines()[-1])["final"] if b.returncode == 0 and b.stdout.strip() else None
    # pico só dos ramos que não morreram junto com A: os abertos em A morreram com o processo
    alive = [e for e in events if e["pid"] not in pid_a] + [e for e in events_a if e["kind"] == "end" or
                                                             any(x["kind"] == "end" and x["i"] == e["i"] for x in events_a)]
    report = {
        "A_returncode": a.returncode,
        "A_started": sorted({e["i"] for e in events_a if e["kind"] == "start"}),
        "A_ended": sorted({e["i"] for e in events_a if e["kind"] == "end"}),
        "A_peak": max_concurrency(events_a),
        "B_returncode": b.returncode,
        "B_started": sorted(e["i"] for e in events_b if e["kind"] == "start"),
        "B_ended": sorted(e["i"] for e in events_b if e["kind"] == "end"),
        "B_peak": max_concurrency(events_b),
        "peak_after_crash": max_concurrency(alive),
        "final_results": (final or {}).get("results"),
        "final_joined": (final or {}).get("joined"),
        "B_stderr_tail": b.stderr[-800:] if b.returncode else "",
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
