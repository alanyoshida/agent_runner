"""Catálogo de templates e agentes com versões (spec flow-catalog; tarefas 4.1 a 4.3)."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path

import pytest
import yaml

from factory.flows import model

pytestmark = pytest.mark.postgres

BUILTIN = Path(model.__file__).resolve().parent / "builtin"


def builtin(name: str) -> dict:
    return yaml.safe_load((BUILTIN / f"{name}.yaml").read_text())


@pytest.fixture
def catalog(pool):
    from factory.flows.catalog import Catalog

    return Catalog(pool)


@pytest.fixture
def seeded(catalog, ana):
    for name in ("recon-planner", "recon-scanner", "network-recon"):
        catalog.save(builtin(name), ana)
    return catalog


# --- esquema (4.1) -----------------------------------------------------------------------------------
def test_v1_database_moves_to_the_new_schema(database_url, tmp_path):
    from factory.server import db

    v1 = tmp_path / "sql"
    v1.mkdir()
    shutil.copy(db.SQL_DIR / "001_inicial.sql", v1)
    with db.connect(database_url) as conn:
        assert db.apply_schema(conn, v1) == ["001_inicial.sql"]
        assert db.apply_schema(conn) == ["002_catalogo.sql"]
        assert db.apply_schema(conn) == []
        tables = {r["tablename"] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
        assert {"flow_templates", "flow_agents", "run_bindings", "threads"} <= tables
        assert db.schema_version(conn) == 2


# --- versões (4.2) -----------------------------------------------------------------------------------
def test_new_version_on_change_and_same_version_without_change(catalog, ana, bruno):
    agent = builtin("recon-scanner")
    assert catalog.save(agent, ana) == {"kind": "Agent", "name": "recon-scanner", "version": 1, "changed": True}
    assert catalog.save(agent, bruno)["changed"] is False
    edited = copy.deepcopy(agent)
    edited["spec"]["systemPrompt"] += "\nNever scan printers."
    assert catalog.save(edited, bruno)["version"] == 2
    assert catalog.get("Agent", "recon-scanner", 1)["document"]["spec"]["systemPrompt"] == agent["spec"]["systemPrompt"]
    current = catalog.get("Agent", "recon-scanner")
    assert current["version"] == 2 and current["created_by"] == "bruno" and current["current_version"] == 2
    assert [(v["version"], v["created_by"]) for v in catalog.versions("Agent", "recon-scanner")] == [(2, "bruno"), (1, "ana")]
    assert [(a["name"], a["version"]) for a in catalog.list("Agent")] == [("recon-scanner", 2)]


def test_template_refers_to_registered_agents(catalog, ana):
    with pytest.raises(model.FlowValidationError) as exc:
        catalog.save(builtin("network-recon"), ana)
    assert {e["message"] for e in exc.value.errors} == {"o agente `recon-planner` não está cadastrado",
                                                        "o agente `recon-scanner` não está cadastrado"}
    assert catalog.list("FlowTemplate") == []


def test_kind_must_match_the_collection(catalog, ana):
    with pytest.raises(model.FlowValidationError) as exc:
        catalog.save(builtin("recon-scanner"), ana, kind="FlowTemplate")
    assert exc.value.errors[0]["message"] == "esperado um documento FlowTemplate, recebido Agent"


def test_agent_in_use_by_a_template_is_not_removed(seeded, ana):
    from factory.server.store import Conflict

    with pytest.raises(Conflict, match="usado pela versão atual de: network-recon"):
        seeded.delete("Agent", "recon-scanner", ana)


def test_document_in_use_by_an_active_run_is_not_removed(seeded, store, ana):
    from factory.server.store import Conflict, NotFound

    thread = store.create_thread(ana, metadata={})
    binding = seeded.bind_run(thread["thread_id"], "network-recon", None, {"scope": "192.168.10.0/24"})
    assert binding.template_version == 1 and binding.agent_versions == {"recon-planner": 1, "recon-scanner": 1}
    assert binding.arguments["scope"] == "192.168.10.0/24" and binding.arguments["language"] == "Portuguese (Brazil)"
    with pytest.raises(Conflict, match="em uso por 1 execução"):
        seeded.delete("FlowTemplate", "network-recon", ana)
    with store.pool.connection() as conn:
        conn.execute("UPDATE threads SET final_state = 'concluída' WHERE thread_id = %s", (thread["thread_id"],))
    seeded.delete("FlowTemplate", "network-recon", ana)
    assert seeded.list("FlowTemplate") == []
    with pytest.raises(NotFound):
        seeded.get("FlowTemplate", "network-recon")
    assert seeded.get("FlowTemplate", "network-recon", 1)["deleted"] is True  # a versão usada continua legível
    seeded.delete("Agent", "recon-scanner", ana)  # sem template atual que o use, sai
    again = seeded.save(builtin("recon-scanner"), ana)
    assert again["version"] == 2 and again["changed"]


def test_bind_run_checks_arguments_before_anything(seeded, store, ana):
    thread = store.create_thread(ana, metadata={})
    with pytest.raises(model.FlowValidationError) as exc:
        seeded.bind_run(thread["thread_id"], "network-recon", None, {"target": "x"})
    assert {e["message"] for e in exc.value.errors} == {"o template não declara o parâmetro `target`",
                                                        "o parâmetro `scope` é obrigatório"}
    assert seeded.binding(thread["thread_id"]) is None


def test_frozen_versions_survive_later_edits(seeded, store, ana):
    thread = store.create_thread(ana, metadata={})
    seeded.bind_run(thread["thread_id"], "network-recon", None, {"scope": "10.0.0.0/24"})
    edited = builtin("recon-scanner")
    edited["spec"]["systemPrompt"] = "versão nova"
    seeded.save(edited, ana)
    binding = seeded.binding(thread["thread_id"])
    resolved = seeded.resolve(binding.template, binding.template_version, binding.agent_versions)
    assert resolved.agent_versions["recon-scanner"] == 1
    assert resolved.agents["recon-scanner"].spec.system_prompt != "versão nova"
    assert seeded.resolve("network-recon", 1).agents["recon-scanner"].spec.system_prompt == "versão nova"


def test_save_if_missing_never_overwrites(catalog, ana):
    assert catalog.save_if_missing(builtin("recon-scanner"), ana)["version"] == 1
    edited = builtin("recon-scanner")
    edited["spec"]["budgetUsd"] = 3
    catalog.save(edited, ana)
    assert catalog.save_if_missing(builtin("recon-scanner"), ana) is None
    assert catalog.get("Agent", "recon-scanner")["version"] == 2


# --- rotas (4.3) -------------------------------------------------------------------------------------
def test_catalog_api(live):
    site = live()
    http = site.http
    yaml_planner = (BUILTIN / "recon-planner.yaml").read_text()
    r = http.post("/api/catalog/agents", content=yaml_planner, headers={"Content-Type": "application/yaml"})
    assert r.status_code == 200 and r.json() == {"kind": "Agent", "name": "recon-planner", "version": 1, "changed": True}
    r = http.post("/api/catalog/agents", json={"document": builtin("recon-scanner")})
    assert r.json()["version"] == 1

    bad = builtin("network-recon")
    bad["spec"]["tasks"][1]["dependencies"] = ["planejar"]
    r = http.post("/api/catalog/templates", json={"yaml": yaml.safe_dump(bad)})
    body = r.json()
    assert r.status_code == 400 and body["error"] == "invalid_argument"
    assert body["errors"][0] == {"path": "spec.tasks.1.dependencies.0", "message": "a tarefa `planejar` não existe neste nível"}
    assert all(e["path"] and e["message"] for e in body["errors"])  # e as consequências, cada uma com o caminho
    assert http.get("/api/catalog/templates").json() == []

    r = http.post("/api/catalog/templates", content=(BUILTIN / "network-recon.yaml").read_text(),
                  headers={"Content-Type": "text/yaml"})
    assert r.json()["version"] == 1
    listed = http.get("/api/catalog/templates").json()
    assert [(t["name"], t["version"], t["updated_by"]) for t in listed] == [("network-recon", 1, "ana")]
    got = http.get("/api/catalog/templates/network-recon").json()
    assert got["document"]["metadata"]["name"] == "network-recon" and got["versions"][0]["created_by"] == "ana"
    exported = http.get("/api/catalog/templates/network-recon/export?version=1")
    assert exported.headers["content-type"].startswith("application/yaml")
    assert "network-recon-v1.yaml" in exported.headers["content-disposition"]
    assert yaml.safe_load(exported.text) == got["document"]
    assert http.get("/api/catalog/templates/network-recon?version=9").status_code == 404
    assert http.get("/api/catalog/templates/network-recon?version=zero").status_code == 400
    schema = http.get("/api/catalog/schema").json()
    assert schema["apiVersion"] == "orcstrator/v1alpha1" and set(schema["schemas"]) == {"FlowTemplate", "Agent"}
    assert http.delete("/api/catalog/agents/recon-planner").status_code == 409


def test_export_and_import_reproduce_the_content(live, tmp_path):
    site = live()
    for name in ("recon-planner", "recon-scanner", "network-recon"):
        site.http.post(f"/api/catalog/{'templates' if name == 'network-recon' else 'agents'}",
                       content=(BUILTIN / f"{name}.yaml").read_text(), headers={"Content-Type": "application/yaml"})
    exported = site.http.get("/api/catalog/templates/network-recon/export").text
    again = model.parse(exported, agent_exists=lambda n: True)
    assert model.canonical(again) == site.http.get("/api/catalog/templates/network-recon").json()["document"]
    # importar o mesmo conteúdo de novo não cria versão
    r = site.http.post("/api/catalog/templates", content=exported, headers={"Content-Type": "application/yaml"})
    assert r.json() == {"kind": "FlowTemplate", "name": "network-recon", "version": 1, "changed": False}


def test_catalog_requires_identity_and_records_the_author(live):
    import httpx

    site = live()
    anon = httpx.Client(base_url=site.url, timeout=10)
    r = anon.post("/api/catalog/agents", json={"document": builtin("recon-scanner")})
    assert r.status_code == 401
    assert anon.get("/api/catalog/agents").status_code == 401
    assert site.http.get("/api/catalog/agents").json() == []
    site.http.post("/api/catalog/agents", json={"document": builtin("recon-scanner")}, headers=site.as_user("bruno"))
    assert site.http.get("/api/catalog/agents/recon-scanner/versions").json()[0]["created_by"] == "bruno"


def test_cidr_route(live):
    site = live()
    body = site.http.get("/api/catalog/cidr", params={"value": "192.168.0.0/16"}).json()
    assert body["addresses"] == 65_536 and body["cidr"] == "192.168.0.0/16"
    r = site.http.get("/api/catalog/cidr", params={"value": "192.168.0.0/33"})
    assert r.status_code == 400 and "não é um CIDR válido" in r.json()["message"]


# --- fluxo de exemplo (9.3) --------------------------------------------------------------------------
def test_first_preparation_registers_the_example(catalog):
    from factory.flows.catalog import seed_builtin

    assert seed_builtin(catalog) == ["recon-planner v1", "recon-scanner v1", "network-recon v1"]
    assert {t["name"] for t in catalog.list("FlowTemplate")} == {"network-recon"}
    assert catalog.get("Agent", "recon-scanner")["created_by"] == "orcstrator"
    assert seed_builtin(catalog) == []


def test_edited_example_is_not_overwritten(catalog, ana):
    from factory.flows.catalog import seed_builtin

    seed_builtin(catalog)
    for prompt in ("v2", "v3"):
        edited = builtin("recon-scanner")
        edited["spec"]["systemPrompt"] = prompt
        catalog.save(edited, ana)
    assert seed_builtin(catalog) == []
    current = catalog.get("Agent", "recon-scanner")
    assert current["version"] == 3 and current["document"]["spec"]["systemPrompt"] == "v3"


def test_server_start_registers_the_example(live):
    site = live(seed=True)
    agents = [a["agent_id"] for a in site.http.post("/agents/search", json={}).json()]
    assert agents == ["frente", "network-recon"]
