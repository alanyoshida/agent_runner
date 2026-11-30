"""Tarefa 10.1, parte do painel: um Run real do `network-recon` conduzido no navegador.

Mesmo servidor e mesmo laboratório de `flow_e2e.py` (modelo real, agentes em `factory-dev`). O login passa pelo
emissor OIDC falso: o pedido de autorização é interceptado no navegador e respondido com o redirecionamento
que o emissor montaria. O Chrome do sistema roda sem janela, com perfil descartável.

Telas conferidas, com captura em factory/probes/out/panel_*.png:
- Nova execução: o formulário gerado dos parâmetros, com a contagem de endereços do CIDR;
- Execução: o portão com o título e o escopo; a aprovação; a contagem de ramos no nó do forEach; o relatório;
- Execuções: a linha do Run com o template e a versão;
- Templates e Agentes: o detalhe do template com o desenho e o YAML, e o formulário do agente com o histórico.

    FACTORY_TEST_DATABASE_URL=postgresql://postgres:teste-local@127.0.0.1:54329/postgres \\
        uv run --project factory --with playwright python factory/probes/flow_panel.py
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import httpx
import yaml
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import flow_e2e as e2e  # noqa: E402
from factory.config import FACTORY_DIR, Settings  # noqa: E402
from factory.flows.catalog import BUILTIN_DIR  # noqa: E402
from factory.flows.deps import RealFlowDeps  # noqa: E402
from factory.server import startup  # noqa: E402

OUT = HERE / "out"


def main() -> None:
    admin_url = os.environ["FACTORY_TEST_DATABASE_URL"]
    work = Path(tempfile.mkdtemp(prefix="flow-panel-"))
    result: dict = {}
    db_name, db_url = e2e.fresh_database(admin_url)
    issuer = e2e.FakeIssuer()
    e2e.lab_up()
    server = None
    OUT.mkdir(exist_ok=True)
    try:
        base = Settings.load()
        flow_settings = replace(base, runs_dir=work / "runs", flow_lab_networks=(e2e.LAB,), model_mode="role")
        cfg = issuer.settings(database_url=db_url, repos_file=work / "repos.toml", panel_dist=FACTORY_DIR / "panel" / "dist",
                              public_url="http://127.0.0.1:4420")
        ctx = startup.build_context(cfg, flow_deps=RealFlowDeps(flow_settings), seed=True)
        server = e2e.Server(ctx, port=4420)  # o endereço público do login
        api = httpx.Client(base_url=server.url, headers=issuer.bearer("ana", exp_in=7200), timeout=30)
        for name in ("recon-planner", "recon-scanner"):
            doc = yaml.safe_load((BUILTIN_DIR / f"{name}.yaml").read_text())
            doc["spec"]["model"] = "factory-dev"
            api.post("/api/catalog/agents", json={"document": doc}).raise_for_status()

        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True)
            page = browser.new_context(viewport={"width": 1400, "height": 1000}).new_page()
            page.set_default_timeout(30000)
            requests: list[str] = []
            page.on("request", lambda r: requests.append(r.url))

            # O Playwright só intercepta o primeiro pedido de uma cadeia de redirecionamentos: o navegador para
            # no endereço de autorização do emissor falso, e o retorno com o código é aberto a seguir.
            page.goto(f"{server.url}/auth/login")
            assert page.url.startswith(issuer.issuer + "/auth"), page.url
            page.goto(issuer.authorize(page.url))
            page.wait_for_url(re.compile(r"http://127\.0\.0\.1:4420/(#.*)?$"))
            page.goto(f"{server.url}/#/nova/network-recon")
            page.get_by_label(re.compile(r"^scope")).fill(e2e.SCOPE)
            page.get_by_text(re.compile(r"128 endereços")).wait_for()
            result["form"] = page.locator("form").inner_text()[:600]
            page.screenshot(path=str(OUT / "panel_1_novo_run.png"), full_page=True)
            page.get_by_role("button", name="Iniciar Run").click()
            page.wait_for_url(re.compile(r".*#/t/[\w-]+$"))
            thread = page.url.rsplit("/", 1)[-1]
            result["thread"] = thread
            started = time.monotonic()
            page.get_by_role("heading", name=re.compile(r"Decisão pendente: Portão")).wait_for(timeout=600000)
            result["gate_after_s"] = round(time.monotonic() - started)
            result["gate_text"] = page.locator("section.card, form.card").first.inner_text()[:900]
            page.screenshot(path=str(OUT / "panel_2_portao.png"), full_page=True)
            page.get_by_role("radio", name="Approve and scan").check()
            page.get_by_role("button", name=re.compile(r"^Enviar")).click()
            page.get_by_text(re.compile(r"\d de \d concluídos")).wait_for(timeout=600000)
            result["branch_note"] = page.get_by_text(re.compile(r"\d de \d concluídos")).first.inner_text()
            page.screenshot(path=str(OUT / "panel_3_ramos.png"), full_page=True)
            page.get_by_role("heading", name="Relatório").wait_for(timeout=1500000)
            page.get_by_text(re.compile(r"Relatório do Run")).wait_for(timeout=60000)
            result["final_after_s"] = round(time.monotonic() - started)
            result["status_badge"] = page.locator(".run-status .badge").inner_text()
            result["report_head"] = page.locator("pre.report").inner_text()[:1200]
            page.screenshot(path=str(OUT / "panel_4_relatorio.png"), full_page=True)
            page.goto(f"{server.url}/#/")
            row = page.get_by_role("row", name=re.compile(r"network-recon v1"))
            row.wait_for()
            result["list_row"] = row.inner_text()
            page.screenshot(path=str(OUT / "panel_5_lista.png"), full_page=True)
            page.goto(f"{server.url}/#/fluxos/network-recon")
            page.get_by_label("YAML de network-recon v1").wait_for()
            result["template_page"] = page.locator("main").inner_text()[:500]
            page.screenshot(path=str(OUT / "panel_6_template.png"), full_page=True)
            page.goto(f"{server.url}/#/agentes/recon-scanner")
            page.get_by_label("System prompt").wait_for()
            result["agent_history"] = page.get_by_role("list", name="Histórico de versões").inner_text()
            page.screenshot(path=str(OUT / "panel_7_agente.png"), full_page=True)
            origins = sorted({re.match(r"^(\w+://[^/]+)", u).group(1) for u in requests if re.match(r"^\w+://", u)})
            result["origins_requested"] = origins
            browser.close()
        t = api.get(f"/threads/{thread}").json()
        result["final_state"] = t["final_state"]
        result["spend"] = t["summary"].get("gasto_total_usd")
        names = e2e.docker("ps", "-a", "--format", "{{.Names}}").stdout.split()
        run_id = t["values"].get("run_id")
        result["leftovers"] = [n for n in names if run_id and run_id in n]
    finally:
        if server is not None:
            server.down()
        e2e.lab_down()
        issuer.close()
        e2e.drop_database(admin_url, db_name)
    (OUT / "flow_panel.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
