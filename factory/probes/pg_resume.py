"""Tarefas 1.2 e 1.3 (change add-run-server-and-panel): checkpoint em Postgres entre processos.

1.2  Um processo leva a frente até a aprovação das specs; outro processo, sobre o mesmo banco, encontra
     a mesma interrupção (mesmo identificador) e a retoma até o fim.
1.3  Um processo morre (`os._exit`) no meio do `dev_acompanhar`; outro processo chama o grafo sem entrada
     nova. A etapa tem que terminar com um envio só do comando.

Usa as dependências falsas dos testes; o "servidor OpenCode" falso guarda os envios num arquivo, para
sobreviver à morte do processo. Precisa de um Postgres descartável:

    docker run -d --rm --name orcfactory-probe-pg -e POSTGRES_PASSWORD=probe -p 127.0.0.1:54329:5432 postgres:17-alpine
    uv run --project factory --with langgraph-checkpoint-postgres --with 'psycopg[binary]' \
        python factory/probes/pg_resume.py
    docker rm -f orcfactory-probe-pg
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from langgraph.checkpoint.postgres import PostgresSaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

import graph_support as gs  # noqa: E402
from factory.config import FIXTURES_DIR  # noqa: E402
from factory.graph.build import build_graph  # noqa: E402

DB = os.environ.get("PROBE_PG", "postgresql://postgres:probe@127.0.0.1:54329/postgres")


class FileServer(gs.FakeServer):
    """FakeServer cujos envios ficam num arquivo: é o que conta os envios através da morte do processo."""

    def __init__(self, path: Path, script: dict) -> None:
        super().__init__(script=script)
        self.path = path
        if path.exists():
            self.sent = [tuple(x) for x in json.loads(path.read_text())]

    def save(self) -> None:
        self.path.write_text(json.dumps(self.sent))


class FileDriver(gs.FakeDriver):
    def send(self, session_id, send_key, text, *, model=None, tools=None) -> bool:
        sent = super().send(session_id, send_key, text, model=model, tools=tools)
        self.server.save()
        return sent


class FileDeps(gs.FakeDeps):
    @contextlib.contextmanager
    def open(self, run_id, progress=None):
        sb = gs.FakeSandbox(run_id, (self.settings.runs_dir / run_id).resolve())
        yield sb, FileDriver(self.server, sb.workspace, progress)


def die(_ws: Path) -> None:
    os._exit(42)  # morte sem `finally` nem tratamento de exceção, como um kill -9


def child(mode: str, work: Path, thread: str, durability: str) -> int:
    scripts = {
        "ate_aprovacao": {"propose": [("ok", gs.proposes)]},
        "aprovar": {"apply": [("ok", gs.applies)], "revisao": [("text", gs.verdict_text("aprovada"))]},
        "morrer_no_propose": {"propose": [("ok", die)]},
        "retomar": {"propose": [("ok", gs.proposes)]},
    }
    server = FileServer(work / f"sent-{thread}.json", scripts[mode])
    cfg = {"configurable": {"thread_id": thread}}
    with PostgresSaver.from_conn_string(DB) as saver:
        saver.setup()
        graph = build_graph(FileDeps(server, work / "runs"), checkpointer=saver)
        if mode in ("ate_aprovacao", "morrer_no_propose"):
            inp = {"item": (FIXTURES_DIR / "item.md").read_text(), "resumo_decisoes": "", "repositorio": str(work / "alvo")}
        elif mode == "aprovar":
            before = graph.get_state(cfg)
            print(json.dumps({"antes": [i.id for i in before.interrupts], "next": list(before.next)}))
            inp = Command(resume={before.interrupts[0].id: {"decisao": "aprovar"}})
        else:  # retomar: sem entrada nova, do último checkpoint
            before = graph.get_state(cfg)
            print(json.dumps({"next_antes": list(before.next), "passo": (before.metadata or {}).get("step"),
                              "chaves_do_estado": len(before.values or {}),
                              "checkpoints": len(list(graph.get_state_history(cfg)))}))
            inp = None
        graph.invoke(inp, cfg, durability=durability)
        state = graph.get_state(cfg)
        print(json.dumps({
            "interrupts": [i.id for i in state.interrupts], "next": list(state.next),
            "estado_final": state.values.get("estado_final"),
            "envios": server.keys(), "chamadas_ao_agente": server.calls,
        }))
    return 0


def spawn(mode: str, work: Path, thread: str, durability: str) -> tuple[int, list[dict]]:
    proc = subprocess.run([sys.executable, __file__, mode, str(work), thread, durability],
                          capture_output=True, text=True, timeout=180)
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    if proc.returncode not in (0, 42):
        print(proc.stderr[-2000:])
    return proc.returncode, lines


def main() -> int:
    ok = True
    with tempfile.TemporaryDirectory(prefix="probe-pg-") as tmp:
        work = Path(tmp)
        gs.make_target(work)
        tag = f"{os.getpid():x}"

        print("== 1.2 interrupção entre dois processos ==")
        thread = f"probe12-{tag}"
        rc, out = spawn("ate_aprovacao", work, thread, "async")
        first = out[-1]
        print(" processo 1:", rc, first)
        rc, out = spawn("aprovar", work, thread, "async")
        print(" processo 2:", rc, out)
        same_id = out[0]["antes"] == first["interrupts"] and len(first["interrupts"]) == 1
        done = out[-1]["estado_final"] == "pronta para integrar"
        print(f" mesmo identificador nos dois processos: {same_id} | retomada concluiu: {done}")
        ok &= same_id and done

        for durability in ("async", "sync"):
            print(f"== 1.3 morte no meio do dev_acompanhar (durability={durability}) ==")
            thread = f"probe13-{durability}-{tag}"
            rc, out = spawn("morrer_no_propose", work, thread, durability)
            print(" processo 1 (morre): código", rc)
            rc, out = spawn("retomar", work, thread, durability)
            print(" processo 2:", rc, out)
            last = out[-1]
            propose_sends = [k for k in last["envios"] if ":propose:" in k]
            one_send = len(propose_sends) == 1
            reached = last["next"] == ["humano_specs"]
            print(f" próximo nó antes de retomar: {out[0]['next_antes']} | envios do propose: {propose_sends}")
            print(f" um envio só: {one_send} | chegou à aprovação: {reached}")
            ok &= one_send and reached
    print("RESULTADO:", "ok" if ok else "FALHOU")
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(child(sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
    raise SystemExit(main())
