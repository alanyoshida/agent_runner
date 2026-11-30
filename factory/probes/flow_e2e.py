"""Tarefas 9.4 e 10.1 (change add-declarative-flows): o `network-recon` no servidor de execuções de verdade.

O servidor sobe com `build_context` sobre um banco novo, com as dependências reais dos fluxos (Docker, OpenCode,
LiteLLM) e o emissor OIDC falso dos testes, para os tokens. A "LAN" é uma rede do Docker de laboratório
(`FACTORY_FLOW_LAB_NETWORKS`), `10.240.0.0/24`:
- alvos dentro do escopo `10.240.0.0/25` em `.10`, `.11` e `.12`, com servidores HTTP;
- um host fora do escopo em `.200`, cujo log mostra se alguém chegou a ele;
- o gateway da rede (`.1`) é a própria máquina, que fica bloqueada mesmo dentro do CIDR.

Modos:
- `mock`  (9.4): `FACTORY_MODEL_MODE=mock-model`; o Run para na falha do `plan` (o modelo falso não grava
  saída), e `abort` o encerra. Confere o cadastro do exemplo, o início pela API, o sandbox, a saída e a limpeza.
- `real` (10.1): os agentes passam a usar `factory-dev` (versão nova no catálogo, como faria o painel). O Run
  chega ao portão, é aprovado por `ana`, uma etapa é interrompida com ramos em andamento, a decisão de ramos
  segue sem os que pararam (`continue-without`) e o Run vai até o relatório. Gasta alguns centavos.

    FACTORY_TEST_DATABASE_URL=postgresql://postgres:teste-local@127.0.0.1:54329/postgres \\
        uv run --project factory python factory/probes/flow_e2e.py real

Grava o resultado em factory/probes/out/flow_e2e_<modo>.json.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path

import httpx
import psycopg
import uvicorn
import yaml
from psycopg.conninfo import conninfo_to_dict, make_conninfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tests" / "server"))
sys.path.insert(0, str(HERE.parent / "tests"))

from support import FakeIssuer  # noqa: E402

from factory.config import AGENT_IMAGE, Settings  # noqa: E402
from factory.flows import model  # noqa: E402
from factory.flows.catalog import BUILTIN_DIR  # noqa: E402
from factory.flows.deps import RealFlowDeps  # noqa: E402
from factory.server import startup  # noqa: E402
from factory.server.app import create_app  # noqa: E402

LAB = "orcfactory-lab"
SCOPE = "10.240.0.0/25"
TARGETS = {"orcfactory-lab-a": "10.240.0.10", "orcfactory-lab-b": "10.240.0.11", "orcfactory-lab-c": "10.240.0.12"}
OUTSIDE = ("orcfactory-lab-fora", "10.240.0.200")
OUT = HERE / "out"


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check, timeout=180)


def lab_up() -> None:
    lab_down()
    docker("network", "create", "--subnet", "10.240.0.0/24", LAB)
    for (name, ip), ports in zip([*TARGETS.items(), OUTSIDE], (["8080", "9090"], ["8080"], ["8000"], ["8080"])):
        cmd = " & ".join(f"python3 -u -m http.server {p}" for p in ports) + " & wait"
        docker("run", "-d", "--name", name, "--network", LAB, "--ip", ip, "--entrypoint", "sh", AGENT_IMAGE, "-c", cmd)


def lab_down() -> None:
    docker("rm", "-f", *TARGETS, OUTSIDE[0], check=False)
    docker("network", "rm", LAB, check=False)


def fresh_database(admin_url: str) -> tuple[str, str]:
    name = f"e2e_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    return name, make_conninfo(**{**conninfo_to_dict(admin_url), "dbname": name})


def drop_database(admin_url: str, name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


class Server:
    def __init__(self, ctx, port: int = 0) -> None:
        self.ctx = ctx
        self.uv = uvicorn.Server(uvicorn.Config(create_app(ctx), host="127.0.0.1", port=port, log_level="warning"))
        self.worker = threading.Thread(target=self.uv.run, daemon=True)
        self.worker.start()
        deadline = time.monotonic() + 15
        while not self.uv.started:
            assert time.monotonic() < deadline, "o servidor não subiu"
            time.sleep(0.05)
        self.url = f"http://127.0.0.1:{self.uv.servers[0].sockets[0].getsockname()[1]}"

    def down(self) -> None:
        self.uv.should_exit = True
        self.worker.join(15)
        for fn in self.ctx.on_shutdown:
            try:
                fn()
            except Exception:
                pass


def wait(http: httpx.Client, thread: str, statuses: tuple[str, ...], timeout: float, log: list) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        t = http.get(f"/threads/{thread}").json()
        if t["status"] in statuses:
            return t
        if time.monotonic() > deadline:
            raise TimeoutError(f"a thread ficou em {t['status']} ({t['summary'].get('etapa')}), esperava {statuses}")
        time.sleep(2)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "mock"
    admin_url = os.environ["FACTORY_TEST_DATABASE_URL"]
    work = Path(tempfile.mkdtemp(prefix=f"flow-e2e-{mode}-"))
    result: dict = {"mode": mode, "scope": SCOPE}
    log: list = []
    db_name, db_url = fresh_database(admin_url)
    issuer = FakeIssuer()
    lab_up()
    server = None
    try:
        base = Settings.load()
        flow_settings = replace(base, runs_dir=work / "runs", flow_lab_networks=(LAB,),
                                model_mode="mock-model" if mode == "mock" else "role")
        cfg = issuer.settings(database_url=db_url, repos_file=work / "repos.toml", panel_dist=work / "dist",
                              max_active_fronts=4)
        ctx = startup.build_context(cfg, flow_deps=RealFlowDeps(flow_settings), seed=True)
        server = Server(ctx)
        http = httpx.Client(base_url=server.url, headers=issuer.bearer("ana", exp_in=7200), timeout=30)
        agents = [a["agent_id"] for a in http.post("/agents/search", json={}).json()]
        result["agents_served"] = agents
        assert "network-recon" in agents
        if mode == "real":
            for name in ("recon-planner", "recon-scanner"):
                doc = yaml.safe_load((BUILTIN_DIR / f"{name}.yaml").read_text())
                doc["spec"]["model"] = "factory-dev"
                saved = http.post("/api/catalog/agents", json={"document": doc}).json()
                result.setdefault("agent_versions_saved", {})[name] = saved["version"]
        thread = http.post("/threads", json={}).json()["thread_id"]
        started = time.monotonic()
        r = http.post(f"/threads/{thread}/commands", json={"id": 1, "method": "run.start", "params": {
            "assistant_id": "network-recon", "input": {"arguments": {"scope": SCOPE, "objective": "Inventory the lab hosts."}}}})
        assert r.status_code == 200, r.text
        result["thread"] = thread
        t = wait(http, thread, ("interrupted", "idle", "error"), 900 if mode == "real" else 300, log)
        result["first_pause"] = {"after_s": round(time.monotonic() - started), "status": t["status"],
                                 "kind": (t["interrupts"] or [{}])[0].get("kind"), "error": t["error"],
                                 "final_state": t["final_state"], "summary": t["summary"],
                                 "causa": t["values"].get("causa")}
        if not t["interrupts"]:
            raise RuntimeError("o Run não parou numa decisão: " + json.dumps(result["first_pause"], ensure_ascii=False))
        run_dir = Path(t["values"].get("run_dir", ""))
        result["run_id"] = t["values"].get("run_id")
        if mode == "mock":
            pending = t["interrupts"][0]
            result["failure"] = pending["payload"]["contexto"]
            plan = json.loads((run_dir / "egress.json").read_text())
            result["egress_plan"] = {k: plan[k] for k in ("scope", "subnet", "egress_ip", "sandbox_ip")}
            result["containers_during_run"] = sorted(n for n in docker("ps", "--format", "{{.Names}}").stdout.split()
                                                     if result["run_id"] in n)
            http.post(f"/threads/{thread}/commands", json={"id": 2, "method": "input.respond", "params": {
                "interrupt_id": pending["interrupt_id"], "response": {"decisao": "abort"}}})
            t = wait(http, thread, ("idle", "error"), 300, log)
        else:
            gate = t["interrupts"][0]
            result["gate"] = {"kind": gate["kind"], "titulo": gate["payload"].get("titulo"),
                              "targets": [x.get("address") for x in gate["payload"]["contexto"]["plan"]["targets"]],
                              "escopo_de_rede": gate["payload"]["contexto"].get("escopo_de_rede")}
            http.post(f"/threads/{thread}/commands", json={"id": 2, "method": "input.respond", "params": {
                "interrupt_id": gate["interrupt_id"], "response": {"action": "approve"}}})
            # Interromper com ramos em andamento: espera um ramo concluir enquanto outro roda.
            stopped = False
            deadline = time.monotonic() + 900
            while time.monotonic() < deadline:
                t = http.get(f"/threads/{thread}").json()
                if t["status"] != "busy":
                    break
                branches = (t["values"].get("branches") or {})
                statuses = [b.get("status") for inst in branches.values() for b in inst.values()]
                items = sum(len(v.get("items") or []) for v in (t["values"].get("foreach") or {}).values())
                if not stopped and statuses.count("concluido") >= 1 and items > len(statuses):
                    run = next(r for r in ctx.store.running_runs() if r["thread_id"] == thread)
                    resp = http.post(f"/runs/{run['run_id']}/cancel")
                    result["stop"] = {"at_s": round(time.monotonic() - started), "http": resp.status_code,
                                      "branches_before": statuses, "items": items}
                    stopped = True
                time.sleep(1)
            t = wait(http, thread, ("interrupted", "idle", "error"), 600, log)
            while t["status"] == "interrupted":
                pending = t["interrupts"][0]
                if pending["kind"] == "falha_ramos":
                    result["branch_decision"] = pending["payload"]["contexto"]
                    answer = {"decisao": "continue-without"}
                elif pending["kind"] == "falha_tarefa":
                    result.setdefault("task_failures", []).append(pending["payload"]["contexto"])
                    answer = {"decisao": "retry"}
                else:
                    answer = {"action": "approve"}
                http.post(f"/threads/{thread}/commands", json={"id": 3, "method": "input.respond", "params": {
                    "interrupt_id": pending["interrupt_id"], "response": answer}})
                t = wait(http, thread, ("interrupted", "idle", "error"), 1200, log)
        result["final"] = {"status": t["status"], "final_state": t["final_state"], "after_s": round(time.monotonic() - started),
                           "summary": t["summary"], "error": t["error"]}
        report = http.get(f"/api/threads/{thread}/report")
        result["report_status"] = report.status_code
        if report.status_code == 200:
            (OUT / f"flow_e2e_{mode}_report.md").parent.mkdir(exist_ok=True)
            (OUT / f"flow_e2e_{mode}_report.md").write_text(report.text)
        record = run_dir / "egress-registro.json"
        result["egress_record"] = json.loads(record.read_text()) if record.exists() else None
        result["outside_host_log"] = docker("logs", OUTSIDE[0], check=False).stderr.strip()[-500:]
        result["history"] = [{k: h.get(k) for k in ("tipo", "tarefa", "instancia", "resultado", "detalhe", "autor", "interrupcao")}
                             for h in t["values"].get("historico", [])]
        names = docker("ps", "-a", "--format", "{{.Names}}").stdout.split() + docker("network", "ls", "--format", "{{.Name}}").stdout.split()
        result["leftovers"] = [n for n in names if result.get("run_id") and result["run_id"] in n]
        keys = ctx.executor.agents.catalog and None
        from factory.gateway import Gateway

        with Gateway(base.litellm_url, base.litellm_master_key) as gw:
            result["keys_left"] = len(gw.run_keys(runs_dir=str((work / "runs").resolve())).get(result.get("run_id"), []))
    finally:
        if server is not None:
            server.down()
        lab_down()
        issuer.close()
        drop_database(admin_url, db_name)
    OUT.mkdir(exist_ok=True)
    (OUT / f"flow_e2e_{mode}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
