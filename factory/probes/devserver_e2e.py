"""Tarefa 10.1: a frente rodando no `langgraph dev` de verdade, com o mock-model, conduzida pela API local.

Com o mock-model o agente só responde "pong": o propose fica incompleto e a frente para numa falha de
etapa (interrupção). É o ponto usado para testar o reinício:

1. inicia a frente (sandbox, envio do propose) e espera a interrupção `falha_etapa`;
2. derruba o servidor do grafo; o sandbox tem que continuar de pé (frente em pausa);
3. sobe o servidor de novo; a interrupção tem que continuar pendente;
4. responde "tentar_de_novo": a frente reconecta ao mesmo sandbox e manda a retomada na mesma sessão;
5. responde "abandonar": sandbox removido, chaves revogadas, relatório e final.json gravados.

    uv run --project factory python factory/probes/devserver_e2e.py
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from factory import sandbox as sbx
from factory.cli import main as cli_main
from factory.config import FACTORY_DIR, FIXTURES_DIR, Settings
from factory.gateway import Gateway
from factory.session import HttpOpenCodeAPI

PORT = 2134
BASE = f"http://127.0.0.1:{PORT}"


def start_server(env: dict[str, str], log: Path) -> subprocess.Popen:
    proc = subprocess.Popen(
        [str(FACTORY_DIR / ".venv" / "bin" / "langgraph"), "dev", "--no-browser", "--no-reload", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=FACTORY_DIR, env=env, stdout=log.open("a"), stderr=subprocess.STDOUT, start_new_session=True,
    )
    for _ in range(90):
        try:
            if httpx.get(f"{BASE}/ok", timeout=2).status_code == 200:
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise SystemExit(f"langgraph dev não subiu; veja {log}")


def stop_server(proc: subprocess.Popen) -> None:
    os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(20)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)


def interrupt_of(thread: str) -> dict | None:
    st = httpx.get(f"{BASE}/threads/{thread}/state", timeout=30).json()
    for task in st.get("tasks", []):
        for i in task.get("interrupts", []):
            return i["value"]
    return None


def run(thread: str, body: dict) -> dict:
    r = httpx.post(f"{BASE}/threads/{thread}/runs/wait", json={"assistant_id": "frente", **body}, timeout=900)
    r.raise_for_status()
    return r.json()


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="e2e-", dir=os.environ.get("TMPDIR") or None))
    runs_dir = work / "runs"
    repo = work / "alvo"
    assert cli_main(["toy-repo", str(repo)]) == 0
    env = {**os.environ, "FACTORY_MODEL_MODE": "mock-model", "FACTORY_MAX_RESUMES": "0",
           "FACTORY_RUNS_DIR": str(runs_dir), "FACTORY_PROPOSE_TIMEOUT_S": "120"}
    log = work / "langgraph-dev.log"
    result: dict = {"work": str(work)}

    server = start_server(env, log)
    try:
        thread = httpx.post(f"{BASE}/threads", json={}, timeout=30).json()["thread_id"]
        t0 = time.monotonic()
        run(thread, {"input": {"item": (FIXTURES_DIR / "item.md").read_text(), "resumo_decisoes": "",
                               "repositorio": str(repo)}})
        first = interrupt_of(thread)
        state = httpx.get(f"{BASE}/threads/{thread}/state", timeout=30).json()["values"]
        run_id = state["run_id"]
        result["1_inicio"] = {"s": round(time.monotonic() - t0, 1), "interrupcao": first and first["tipo"],
                              "causa": first and first["contexto"]["causa"][:200], "run_id": run_id}

        stop_server(server)
        container = f"orcfactory-{run_id}"
        result["2_servidor_parado"] = {"sandbox": sbx.container_state(container)}

        server = start_server(env, log)
        again = interrupt_of(thread)
        result["3_apos_reinicio"] = {"interrupcao": again and again["tipo"], "mesma": again == first}

        run(thread, {"command": {"resume": {"decisao": "tentar_de_novo", "orientacao": "continue"}}})
        sb = sbx.attach(run_id, runs_dir)
        api = HttpOpenCodeAPI(sb.base_url, sb.auth)
        try:
            sessions = {m["info"]["sessionID"] for s in [state["sessao_dev"]] for m in api.messages(s)}
            users = [m for m in api.messages(state["sessao_dev"]) if m["info"]["role"] == "user"]
        finally:
            api.close()
        third = interrupt_of(thread)
        result["4_tentar_de_novo"] = {"interrupcao": third and third["tipo"], "mensagens_usuario_na_sessao": len(users),
                                      "sessoes": len(sessions)}

        final = run(thread, {"command": {"resume": {"decisao": "abandonar"}}})
        s = Settings.load()
        with Gateway(s.litellm_url, s.litellm_master_key) as gw:
            keys_left = gw.run_keys(run_id).get(run_id, [])
        run_dir = runs_dir / run_id
        report = json.loads((run_dir / "report.json").read_text()) if (run_dir / "report.json").exists() else {}
        result["5_abandonar"] = {
            "estado_final": final.get("estado_final"), "sandbox": sbx.container_state(container),
            # Sem login, as decisões ficam com o autor "local" (spec front-graph, operação sem identidade).
            "decisoes": [(d.get("interrupcao"), d.get("resposta", {}).get("decisao"), d.get("autor")) for d in report.get("decisoes_humanas", [])],
            "chaves_ativas": len(keys_left), "report_md": (run_dir / "report.md").exists(),
            "final_json": json.loads((run_dir / "final.json").read_text()) if (run_dir / "final.json").exists() else None,
            "repo_intacto": subprocess.run(["git", "branch"], cwd=repo, capture_output=True, text=True).stdout.split(),
        }
    finally:
        stop_server(server)

    out = Path(__file__).parent / "out" / "devserver_e2e.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
