"""Tarefa 10.2 (change add-declarative-flows): o `network-recon` contra um CIDR da rede real do usuário.

Sobe o servidor de execuções de verdade (porta 4420, banco novo, emissor OIDC falso para o token), cadastra o
exemplo com os agentes em `factory-dev` e inicia um Run com o CIDR dado. Não aprova nada: a aprovação do plano
é do usuário, enviada de fora pela API com o token gravado em `--token-file` (permissão 600).

Fica no ar até o arquivo `--stop-file` existir; então derruba o servidor e apaga o banco.

    FACTORY_TEST_DATABASE_URL=... uv run --project factory python factory/probes/flow_real_network.py \\
        --scope 172.30.0.0/16 --token-file /caminho/token --stop-file /caminho/parar --state-file /caminho/estado.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import httpx
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import flow_e2e as e2e  # noqa: E402
from factory.config import FACTORY_DIR, Settings  # noqa: E402
from factory.flows.catalog import BUILTIN_DIR  # noqa: E402
from factory.flows.deps import RealFlowDeps  # noqa: E402
from factory.server import startup  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", required=True)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--stop-file", required=True)
    ap.add_argument("--state-file", required=True)
    args = ap.parse_args()
    admin_url = os.environ["FACTORY_TEST_DATABASE_URL"]
    work = Path(tempfile.mkdtemp(prefix="flow-real-"))
    db_name, db_url = e2e.fresh_database(admin_url)
    issuer = e2e.FakeIssuer()
    server = None
    try:
        flow_settings = replace(Settings.load(), runs_dir=work / "runs", flow_lab_networks=(), model_mode="role")
        cfg = issuer.settings(database_url=db_url, repos_file=work / "repos.toml", panel_dist=FACTORY_DIR / "panel" / "dist",
                              public_url="http://127.0.0.1:4420")
        ctx = startup.build_context(cfg, flow_deps=RealFlowDeps(flow_settings), seed=True)
        server = e2e.Server(ctx, port=4420)
        token = issuer.bearer("ana", exp_in=6 * 3600)["Authorization"]
        fd = os.open(args.token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(token)
        api = httpx.Client(base_url=server.url, headers={"Authorization": token}, timeout=30)
        for name in ("recon-planner", "recon-scanner"):
            doc = yaml.safe_load((BUILTIN_DIR / f"{name}.yaml").read_text())
            doc["spec"]["model"] = "factory-dev"
            api.post("/api/catalog/agents", json={"document": doc}).raise_for_status()
        thread = api.post("/threads", json={}).json()["thread_id"]
        r = api.post(f"/threads/{thread}/commands", json={"id": 1, "method": "run.start", "params": {
            "assistant_id": "network-recon", "input": {"arguments": {"scope": args.scope}}}})
        r.raise_for_status()
        Path(args.state_file).write_text(json.dumps({"thread": thread, "url": server.url, "runs_dir": str(work / "runs")}))
        print(f"servidor em {server.url}; Run na thread {thread}", flush=True)
        while not Path(args.stop_file).exists():
            time.sleep(2)
    finally:
        if server is not None:
            server.down()
        issuer.close()
        e2e.drop_database(admin_url, db_name)
        print("servidor parado e banco removido", flush=True)


if __name__ == "__main__":
    main()
