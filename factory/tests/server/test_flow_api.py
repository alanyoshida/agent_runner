"""Templates de fluxo servidos pelo servidor de execuções (spec run-server; tarefas 7.1 a 7.3)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from factory.flows import model

pytestmark = pytest.mark.postgres

BUILTIN = Path(model.__file__).resolve().parent / "builtin"


def agent_doc(name: str, prompt: str = "faça") -> dict:
    return {"apiVersion": "orcstrator/v1alpha1", "kind": "Agent", "metadata": {"name": name},
            "spec": {"systemPrompt": prompt, "model": "mock-model", "budgetUsd": 0.1}}


def flow_doc(name: str = "inventario", *, extra_task: bool = False) -> dict:
    tasks = [{"name": "plan", "agent": {"ref": "a1", "prompt": "escopo {{ workflow.parameters.scope }}",
                                        "output": {"file": "plan.json"}}},
             {"name": "approve-plan", "dependencies": ["plan"],
              "gate": {"context": {"plan": "{{ tasks.plan.outputs }}"},
                       "actions": [{"id": "approve"}, {"id": "reject", "effect": "reject"}]}},
             {"name": "report", "dependencies": ["approve-plan"],
              "agent": {"ref": "a1", "prompt": "relate", "output": {"file": "report.md"}}}]
    if extra_task:
        tasks.append({"name": "extra", "dependencies": ["report"],
                      "agent": {"ref": "a1", "prompt": "mais", "output": {"file": "extra.json"}}})
    return {"apiVersion": "orcstrator/v1alpha1", "kind": "FlowTemplate", "metadata": {"name": name, "description": "teste"},
            "spec": {"arguments": {"parameters": [{"name": "scope", "type": "cidr", "required": True}]},
                     "sandbox": {"image": "img:1", "egress": "{{ workflow.parameters.scope }}"}, "tasks": tasks}}


SCRIPT = {"plan": [("ok", {"targets": ["a"]})], "report": [("ok", "# feito")], "extra": [("ok", {"x": 1})]}


def seed(site) -> None:
    site.save("agents", agent_doc("a1"))
    site.save("templates", flow_doc())


# --- registro (7.1) ----------------------------------------------------------------------------------
def test_saved_template_is_served_without_restart(live):
    site = live(flow_script=SCRIPT)
    assert [a["agent_id"] for a in site.http.post("/agents/search", json={}).json()] == ["frente"]
    seed(site)
    agents = {a["agent_id"]: a for a in site.http.post("/agents/search", json={}).json()}
    assert set(agents) == {"frente", "inventario"}
    meta = agents["inventario"]["metadata"]
    assert meta["kind"] == "flow" and meta["version"] == 1
    assert meta["parameters"] == [{"name": "scope", "type": "cidr", "required": True, "default": None, "description": ""}]
    assert "plan" in meta["step_nodes"] and agents["frente"]["metadata"]["kind"] == "code"
    assert site.http.get("/agents/inventario").json()["agent_id"] == "inventario"


def test_paused_run_resumes_with_its_own_version_after_restart(live):
    site = live(flow_script=SCRIPT)
    seed(site)
    thread = site.start_flow("inventario", {"scope": "192.168.10.0/24"})
    pending = site.pending(thread)
    assert pending["kind"] == "portao" and pending["payload"]["contexto"]["plan"] == {"targets": ["a"]}
    site.save("templates", flow_doc(extra_task=True))  # versão 2, com uma tarefa a mais
    site.restart()
    assert site.http.get("/agents/inventario").json()["metadata"]["version"] == 2
    assert site.respond(thread, pending["interrupt_id"], {"action": "approve"}).status_code == 200
    done = site.wait(thread, "idle")
    assert done["final_state"] == "concluída"
    assert "extra" not in done["values"]["outputs"]  # a versão 1 não tem a tarefa extra
    structure = site.http.get(f"/api/threads/{thread}/graph").json()
    assert structure["version"] == 1 and "extra" not in {n["id"] for n in structure["nodes"]}


# --- início (7.2) ------------------------------------------------------------------------------------
def test_start_a_template(live):
    site = live(flow_script=SCRIPT)
    seed(site)
    thread = site.start_flow("inventario", {"scope": "192.168.10.0/24"})
    pending = site.pending(thread)
    t = site.thread(thread)
    assert t["agent_id"] == "inventario"
    assert t["summary"]["template"] == "inventario" and t["summary"]["versao"] == 1
    assert t["summary"]["escopo"] == "192.168.10.0/24" and t["summary"]["agentes"] == {"a1": 1}
    assert t["summary"]["etapa"] == "plan" and t["status"] == "interrupted"  # a última tarefa iniciada; a lista mostra "aguardando decisão"
    assert site.flow_deps.provisioned[0]["scope"] == "192.168.10.0/24"
    assert pending["payload"]["contexto"]["escopo_de_rede"]["enderecos"] == 256
    binding = site.ctx.catalog.binding(thread)
    assert binding.template_version == 1 and binding.arguments == {"scope": "192.168.10.0/24"}


def test_input_outside_the_parameters_is_refused_before_anything(live):
    site = live(flow_script=SCRIPT)
    seed(site)
    thread = site.new_thread()
    r = site.command(thread, "run.start", {"assistant_id": "inventario", "input": {"arguments": {}}})
    body = r.json()
    assert r.status_code == 400 and "o parâmetro `scope` é obrigatório" in body["message"]
    assert body["errors"] == [{"path": "arguments.scope", "message": "o parâmetro `scope` é obrigatório"}]
    r = site.command(thread, "run.start", {"assistant_id": "inventario", "input": {"arguments": {"scope": "x/99"}}})
    assert r.status_code == 400 and "não é um CIDR válido" in r.json()["message"]
    r = site.command(thread, "run.start", {"assistant_id": "inventario", "input": {"scope": "192.168.10.0/24"}})
    assert r.status_code == 400 and "arguments" in r.json()["message"]
    assert site.thread(thread)["status"] == "idle" and site.ctx.catalog.binding(thread) is None
    assert site.flow_deps.provisioned == []


def test_agent_edited_during_a_run_keeps_the_frozen_version(live):
    site = live(flow_script=SCRIPT)
    seed(site)
    thread = site.start_flow("inventario", {"scope": "10.0.0.0/24"})
    pending = site.pending(thread)
    site.save("agents", agent_doc("a1", prompt="versão nova"))
    assert site.http.get("/api/catalog/agents/a1").json()["version"] == 2
    site.respond(thread, pending["interrupt_id"], {"action": "approve"})
    site.wait(thread, "idle")
    report = site.http.get(f"/api/threads/{thread}/report").text
    assert "`a1` v1" in report and "**Template:** `inventario` v1" in report
    other = site.start_flow("inventario", {"scope": "10.0.1.0/24"})
    site.pending(other)
    assert site.ctx.catalog.binding(other).agent_versions == {"a1": 2}


# --- estrutura e limite (7.3) ------------------------------------------------------------------------
def test_structure_of_a_template_version(live):
    site = live()
    for name in ("recon-planner", "recon-scanner"):
        site.http.post("/api/catalog/agents", content=(BUILTIN / f"{name}.yaml").read_text(),
                       headers={"Content-Type": "application/yaml"})
    recon = yaml.safe_load((BUILTIN / "network-recon.yaml").read_text())
    site.save("templates", recon)
    second = copy.deepcopy(recon)
    second["spec"]["tasks"].append({"name": "summary", "dependencies": ["report"], "agent": {
        "ref": "recon-planner", "prompt": "resuma", "output": {"file": "summary.md"}}})
    site.save("templates", second)
    v2 = site.http.get("/api/agents/network-recon/graph", params={"version": 2}).json()
    v1 = site.http.get("/api/agents/network-recon/graph", params={"version": 1}).json()
    assert v2["version"] == 2 and "summary" in {t["name"] for t in v2["tasks"]}
    assert "summary" not in {t["name"] for t in v1["tasks"]}
    kinds = {t["name"]: t["kind"] for t in v2["tasks"]}
    assert kinds == {"plan": "agent", "approve-plan": "gate", "rounds": "repeatUntil", "pick": "agent",
                     "scan": "forEach", "consolidate": "aggregate", "report": "agent", "summary": "agent"}
    by_id = {n["id"]: n for n in v2["nodes"]}
    assert by_id["scan.ramo"]["task"] == "scan" and by_id["scan.ramo"]["task_kind"] == "forEach"
    assert by_id["approve-plan"]["kind"] == "human" and by_id["plan"]["kind"] == "step"
    deps = {(e["source"], e["target"]) for e in v2["edges"]}
    assert ("plan", "approve-plan") in deps and ("scan.ramo", "scan.juncao") in deps
    frente = site.http.get("/api/agents/frente/graph").json()
    assert "tasks" not in frente and any(n["id"] == "humano_specs" for n in frente["nodes"])


def test_front_and_flow_runs_share_the_limit(live):
    from graph_support import proposes

    site = live({"propose": [("ok", proposes)]}, flow_script=SCRIPT, max_active_fronts=2)
    seed(site)
    front = site.start()
    site.pending(front)
    flow = site.start_flow("inventario", {"scope": "10.0.0.0/24"})
    site.pending(flow)
    third = site.new_thread()
    r = site.command(third, "run.start", {"assistant_id": "inventario", "input": {"arguments": {"scope": "10.0.2.0/24"}}})
    body = r.json()
    assert r.status_code == 409 and body["message"] == "2 de 2 frentes ativas" and body["active"] == 2
    assert site.http.get("/api/limits").json() == {"active": 2, "limit": 2}


def test_start_answers_before_the_sandbox_is_provisioned(live):
    site = live(flow_script=SCRIPT)
    seed(site)
    site.flow_deps.gate.clear()  # segura o provisionamento
    try:
        thread = site.start_flow("inventario", {"scope": "10.0.0.0/24"})
        assert site.thread(thread)["status"] == "busy" and site.flow_deps.provisioned == []
    finally:
        site.flow_deps.gate.set()
    assert site.pending(thread)["kind"] == "portao" and len(site.flow_deps.provisioned) == 1
