"""Tarefa 9.1: a frente rodando no `factory serve` de verdade, com o mock-model, conduzida pela API com token.

Equivale à `devserver_e2e.py`, no servidor de execuções. Com o mock-model o agente só responde "pong": o
propose fica incompleto e a frente para numa falha de etapa.

1. inicia a frente como `ana` (sandbox, envio do propose) e espera a interrupção `falha_etapa`;
2. derruba o servidor; o sandbox tem que continuar de pé (frente em pausa);
3. sobe o servidor de novo; a interrupção tem que continuar pendente, com o mesmo identificador;
4. `ana` responde "tentar_de_novo": a frente reconecta ao mesmo sandbox e manda a retomada na mesma sessão;
5. `ana` responde "abandonar": sandbox removido, chaves revogadas, relatório com o autor das duas decisões.

Antes de tudo confere a identidade: sem token e com o token de `bruno` (sem o papel) nada é aceito, e um
caminho livre no lugar do nome do repositório é recusado.

Precisa do gateway (`factory gateway up`, que sobe também o Postgres do servidor), da imagem do agente e do
Keycloak de desenvolvimento (`factory keycloak up`), com as três variáveis FACTORY_OIDC_* no `factory/.env`.

    uv run --project factory python factory/probes/server_e2e.py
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
from factory.config import DOCKER_DIR, FACTORY_DIR, FIXTURES_DIR, ServerSettings, Settings
from factory.gateway import Gateway
from factory.session import HttpOpenCodeAPI

PORT = int(os.environ.get("FACTORY_E2E_PORT", "4429"))
BASE = f"http://127.0.0.1:{PORT}"
REALM = json.loads((DOCKER_DIR / "keycloak" / "factory-dev-realm.json").read_text())
PASSWORDS = {u["username"]: u["credentials"][0]["value"] for u in REALM["users"]}  # só de desenvolvimento


def start_server(env: dict[str, str], log: Path) -> subprocess.Popen:
    proc = subprocess.Popen([str(FACTORY_DIR / ".venv" / "bin" / "factory"), "serve"], cwd=FACTORY_DIR, env=env,
                            stdout=log.open("a"), stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(60):
        if proc.poll() is not None:
            raise SystemExit(f"factory serve terminou na subida; veja {log}:\n{log.read_text()[-1500:]}")
        try:
            if httpx.get(f"{BASE}/health", timeout=2).status_code == 200:
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise SystemExit(f"factory serve não subiu; veja {log}")


def stop_server(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(20)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)


def token(settings: ServerSettings, username: str) -> dict[str, str]:
    response = httpx.post(f"{settings.oidc_issuer}/protocol/openid-connect/token", timeout=15, data={
        "grant_type": "password", "client_id": settings.oidc_client_id, "client_secret": settings.oidc_client_secret,
        "username": username, "password": PASSWORDS[username]})
    response.raise_for_status()
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def command(thread: str, method: str, params: dict, auth: dict[str, str]) -> httpx.Response:
    return httpx.post(f"{BASE}/threads/{thread}/commands", json={"id": 1, "method": method, "params": params},
                      headers=auth, timeout=60)


def wait_for(thread: str, auth: dict[str, str], *statuses: str, timeout: float = 600) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        data = httpx.get(f"{BASE}/threads/{thread}", headers=auth, timeout=30).json()
        if data.get("status") in statuses:
            return data
        if time.monotonic() > deadline:
            raise SystemExit(f"a thread ficou em {data.get('status')!r}, esperava {statuses}")
        time.sleep(1)


def main() -> int:
    server_settings = ServerSettings.load()
    work = Path(tempfile.mkdtemp(prefix="e2e-serve-", dir=os.environ.get("TMPDIR") or None))
    runs_dir, repo, repos = work / "runs", work / "alvo", work / "repos.toml"
    assert cli_main(["toy-repo", str(repo)]) == 0
    repos.write_text(f'[repos]\ntoy = "{repo}"\n')
    env = {**os.environ, "FACTORY_MODEL_MODE": "mock-model", "FACTORY_MAX_RESUMES": "0", "FACTORY_RUNS_DIR": str(runs_dir),
           "FACTORY_PROPOSE_TIMEOUT_S": "120", "FACTORY_SERVER_PORT": str(PORT), "FACTORY_PUBLIC_URL": BASE,
           "FACTORY_REPOS_FILE": str(repos)}
    log = work / "factory-serve.log"
    result: dict = {"work": str(work)}

    server = start_server(env, log)
    try:
        ana = token(server_settings, "ana")
        anonymous = httpx.post(f"{BASE}/threads", json={}, timeout=15)
        without_role = httpx.post(f"{BASE}/threads", json={}, headers=token(server_settings, "bruno"), timeout=15)
        result["0_identidade"] = {"sem_token": anonymous.status_code, "sem_o_papel": without_role.status_code,
                                  "eu": httpx.get(f"{BASE}/api/me", headers=ana, timeout=15).json().get("username")}

        thread = httpx.post(f"{BASE}/threads", json={}, headers=ana, timeout=30).json()["thread_id"]
        t0 = time.monotonic()
        by_path = command(thread, "run.start", {"assistant_id": "frente", "input": {
            "item": (FIXTURES_DIR / "item.md").read_text(), "resumo_decisoes": "", "repositorio": str(repo)}}, ana)
        started = command(thread, "run.start", {"assistant_id": "frente", "input": {
            "item": (FIXTURES_DIR / "item.md").read_text(), "resumo_decisoes": "", "repositorio": "toy"}}, ana)
        started.raise_for_status()
        first = wait_for(thread, ana, "interrupted")
        pending = first["interrupts"][0]
        run_id = first["values"]["run_id"]
        result["1_inicio"] = {"s": round(time.monotonic() - t0, 1), "caminho_livre_recusado": by_path.status_code,
                              "interrupcao": pending["kind"], "causa": pending["payload"]["contexto"]["causa"][:200],
                              "acoes": [a["id"] for a in pending["payload"]["acoes"]], "run_id": run_id}

        stop_server(server)
        container = f"orcfactory-{run_id}"
        result["2_servidor_parado"] = {"sandbox": sbx.container_state(container)}

        server = start_server(env, log)
        ana = token(server_settings, "ana")
        again = wait_for(thread, ana, "interrupted", timeout=30)["interrupts"][0]
        result["3_apos_reinicio"] = {"interrupcao": again["kind"], "mesmo_identificador": again["interrupt_id"] == pending["interrupt_id"]}

        command(thread, "input.respond", {"interrupt_id": again["interrupt_id"],
                                          "response": {"decisao": "tentar_de_novo", "orientacao": "continue"}}, ana).raise_for_status()
        time.sleep(1)
        third = wait_for(thread, ana, "interrupted")["interrupts"][0]
        sb = sbx.attach(run_id, runs_dir)
        api = HttpOpenCodeAPI(sb.base_url, sb.auth)
        try:
            users = [m for m in api.messages(first["values"]["sessao_dev"]) if m["info"]["role"] == "user"]
        finally:
            api.close()
        result["4_tentar_de_novo"] = {"interrupcao": third["kind"], "identificador_novo": third["interrupt_id"] != again["interrupt_id"],
                                      "mensagens_usuario_na_sessao": len(users)}

        command(thread, "input.respond", {"interrupt_id": third["interrupt_id"], "response": {"decisao": "abandonar"}}, ana).raise_for_status()
        final = wait_for(thread, ana, "idle", "error")
        s = Settings.load()
        with Gateway(s.litellm_url, s.litellm_master_key) as gw:
            keys_left = gw.run_keys(run_id).get(run_id, [])
        run_dir = runs_dir / run_id
        report = json.loads((run_dir / "report.json").read_text()) if (run_dir / "report.json").exists() else {}
        served = httpx.get(f"{BASE}/api/threads/{thread}/report", headers=ana, timeout=30)
        result["5_abandonar"] = {
            "estado_final": final.get("final_state"), "sandbox": sbx.container_state(container), "chaves_ativas": len(keys_left),
            "decisoes": [(d.get("interrupcao"), d.get("resposta", {}).get("decisao"), d.get("autor")) for d in report.get("decisoes_humanas", [])],
            "relatorio_pela_api": served.status_code, "autor_no_relatorio": "por **ana**" in served.text,
            "repo_intacto": subprocess.run(["git", "branch"], cwd=repo, capture_output=True, text=True).stdout.split(),
        }
    finally:
        stop_server(server)

    out = Path(__file__).parent / "out" / "server_e2e.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
