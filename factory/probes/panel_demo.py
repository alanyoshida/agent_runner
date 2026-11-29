"""Servidor de execuções com um agente de mentira, para ver o painel funcionando sem gastar modelo.

Sobe o servidor de verdade (login pelo Keycloak de desenvolvimento, Postgres, executor, eventos) e troca só
o sandbox e o agente pelas dependências falsas dos testes, com uma etapa que leva alguns segundos e publica
progresso. Serve para conferir o painel num navegador; não substitui a sonda `server_e2e.py`.

Precisa do Keycloak de desenvolvimento em 127.0.0.1:4430 e de um Postgres:

    FACTORY_DEMO_DATABASE_URL=postgresql://postgres:<senha>@127.0.0.1:54329/postgres \
        uv run --project factory python factory/probes/panel_demo.py <pasta-de-trabalho>

Abra http://127.0.0.1:4420 e entre com um usuário do realm de exemplo.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import time
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FACTORY / "tests"))

import graph_support as gs  # noqa: E402
import uvicorn  # noqa: E402

from factory.cli import main as cli_main  # noqa: E402
from factory.config import PANEL_DIST, ServerSettings  # noqa: E402
from factory.server import startup  # noqa: E402
from factory.server.app import create_app  # noqa: E402
from factory.session import Outcome, StepResult  # noqa: E402

STEP_SECONDS = float(os.environ.get("FACTORY_DEMO_STEP_S", "12"))
ACTIONS = {"propose": gs.proposes, "ajuste": gs.adjusts, "apply": gs.applies, "correcao": gs.touches}


class DemoDriver(gs.FakeDriver):
    def _behave(self, step, check, counters, should_stop=None):
        c = counters or gs.StepCounters()
        started = time.monotonic()
        tick = 0
        while time.monotonic() - started < STEP_SECONDS:
            if should_stop is not None and should_stop():
                c.active_s += time.monotonic() - started
                return StepResult(Outcome.STOPPED, "interrompida pelo operador", c)
            if int(time.monotonic() - started) >= tick:
                tick += 1
                c.tool_calls += 1
                c.tokens["input"] = c.tokens.get("input", 0) + 900
                c.tokens["output"] = c.tokens.get("output", 0) + 150
                self.progress({"etapa": step, "tipo": "texto", "texto": f"({step}) passo {tick}: lendo o repositório e editando arquivos."})
                self.progress({"etapa": step, "tipo": "ferramenta", "ferramenta": ["read", "edit", "bash"][tick % 3]})
                self.progress({"etapa": step, "tipo": "tokens", "tokens": dict(c.tokens)})
            time.sleep(0.1)
        c.active_s += time.monotonic() - started
        if step == "revisao":
            c.last_message = gs.verdict_text("aprovada")
            return StepResult(Outcome.COMPLETED, "ok", c)
        ACTIONS[step](self.ws)
        r = check()
        return StepResult(Outcome.COMPLETED if r.ok else Outcome.INCOMPLETE, r.detail, c)


class DemoDeps(gs.FakeDeps):
    def open(self, run_id, progress=None):
        import contextlib

        @contextlib.contextmanager
        def opened():
            sb = gs.FakeSandbox(run_id, (self.settings.runs_dir / run_id).resolve())
            yield sb, DemoDriver(self.server, sb.workspace, progress)

        return opened()


def main() -> int:
    work = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
    database_url = os.environ.get("FACTORY_DEMO_DATABASE_URL")
    if work is None or not database_url:
        print(__doc__)
        return 2
    work.mkdir(parents=True, exist_ok=True)
    repo = work / "alvo"
    if not repo.exists():
        cli_main(["toy-repo", str(repo)])
        (repo / ".factory.toml").write_text(f'[checks]\ntest = "{sys.executable} -m pytest -q -p no:cacheprovider"\n')
        gs.gitops.git(repo, "add", "-A")
        gs.gitops.git(repo, *gs.gitops.GIT_IDENTITY, "commit", "-q", "-m", "config da fábrica")
    repos = work / "repos.toml"
    repos.write_text(f'[repos]\ntoy = "{repo}"\n')
    realm = json.loads((FACTORY / "docker" / "keycloak" / "factory-dev-realm.json").read_text())
    client = realm["clients"][0]
    port = int(os.environ.get("FACTORY_SERVER_PORT", "4420"))
    settings = ServerSettings(
        oidc_issuer=os.environ.get("FACTORY_OIDC_ISSUER", f"http://127.0.0.1:4430/realms/{realm['realm']}"),
        oidc_client_id=client["clientId"], oidc_client_secret=client["secret"],
        public_url=os.environ.get("FACTORY_PUBLIC_URL", f"http://127.0.0.1:{port}"), port=port,
        database_url=database_url, session_key=secrets.token_urlsafe(48), repos_file=repos, panel_dist=PANEL_DIST,
        max_active_fronts=int(os.environ.get("FACTORY_MAX_ACTIVE_FRONTS", "3")))
    try:
        ctx = startup.build_context(settings, deps=DemoDeps(gs.FakeServer(), work / "runs"))
    except Exception as exc:
        print(f"panel_demo: {exc}", file=sys.stderr)
        return 2
    print(f"painel de demonstração em {settings.public_url} (etapas de {STEP_SECONDS:.0f} s; nenhum modelo é chamado)")
    uvicorn.run(create_app(ctx), host="127.0.0.1", port=port, proxy_headers=True, forwarded_allow_ips="127.0.0.1",
                log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
