"""Fluxo de exemplo de reconhecimento de rede (spec network-recon-flow; tarefa 9.1), com dependências falsas."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from factory.flows import model
from factory.flows.tasks import read_output
from flow_support import BUILTIN, Flow

SCOPE = "192.168.10.0/24"


def docs():
    agents = {n: model.parse((BUILTIN / f"{n}.yaml").read_text()) for n in ("recon-planner", "recon-scanner")}
    raw = yaml.safe_load((BUILTIN / "network-recon.yaml").read_text())
    return agents, raw


def test_documents_are_valid_and_scope_is_the_egress():
    agents, raw = docs()
    doc = model.parse(raw, agent_exists=agents.__contains__)
    assert doc.spec.sandbox.image == "orcfactory-recon:0.1" and doc.spec.sandbox.egress == "{{ workflow.parameters.scope }}"
    scope = doc.parameters()["scope"]
    assert scope.type == "cidr" and scope.required
    assert doc.agent_refs() == {"recon-planner", "recon-scanner"}
    assert [t.name for t in doc.spec.tasks] == ["plan", "approve-plan", "rounds", "report"]


def test_run_without_scope_is_refused():
    agents, raw = docs()
    doc = model.parse(raw, agent_exists=agents.__contains__)
    try:
        model.resolve_arguments(doc, {})
    except model.FlowValidationError as exc:
        assert exc.errors == [{"path": "arguments.scope", "message": "o parâmetro `scope` é obrigatório"}]
    else:
        raise AssertionError("o Run sem escopo deveria ser recusado")


def test_plan_with_a_target_outside_the_scope_is_refused(tmp_path: Path):
    _, raw = docs()
    schema = raw["spec"]["tasks"][0]["agent"]["output"]["schema"]
    plan = {"targets": [{"id": "gw", "address": "192.168.10.1", "techniques": ["tcp connect"], "rationale": "gateway"},
                        {"id": "x", "address": "10.0.0.5", "techniques": [], "rationale": "?"}], "notes": ""}
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    ok, detail = read_output(path, "plan.json", schema, SCOPE)
    assert not ok and "`targets/1/address`: '10.0.0.5' está fora do escopo autorizado 192.168.10.0/24" in detail
    plan["targets"].pop()
    path.write_text(json.dumps(plan))
    assert read_output(path, "plan.json", schema, SCOPE)[0]


def test_prompts_forbid_authentication_and_exploitation():
    agents, _ = docs()
    for doc in agents.values():
        text = doc.spec.system_prompt.lower()
        assert "authorized" in text and "never attempt authentication" in text or "authentication attempts" in text
        assert "exploitation" in text and "brute force" in text
        assert doc.spec.tools.webfetch == "deny"
    assert "-sT" in agents["recon-scanner"].spec.system_prompt and "-T3" in agents["recon-scanner"].spec.system_prompt


def finding(inst: str, text: str) -> dict:
    target = text.split("Target `")[1].split("`")[0]
    return {"target": target, "reachable": target != "printer", "incomplete": [], "notes": "",
            "hosts": [] if target == "printer" else [{"address": "192.168.10.7", "ports": [
                {"port": 22, "protocol": "tcp", "state": "open", "service": "ssh", "version": "OpenSSH 9.6",
                 "evidence": "22/tcp open ssh OpenSSH 9.6"}]}]}


def test_full_run_with_fakes(tmp_path: Path):
    agents, raw = docs()
    plan = {"targets": [{"id": "srv", "address": "192.168.10.7", "techniques": ["top ports"], "rationale": "servidor"},
                        {"id": "printer", "address": "192.168.10.9", "techniques": ["top ports"], "rationale": "impressora"}],
            "notes": ""}
    consolidated_1 = {"complete": False, "hosts": [], "unreachable": [{"target": "printer", "reason": "sem resposta"}],
                      "gaps": [{"address": "192.168.10.7", "ports": "8443", "reason": "serviço não identificado"}]}
    consolidated_2 = {**consolidated_1, "complete": True, "gaps": []}
    script = {
        "plan": [("ok", plan)],
        "pick@1": [("ok", {"targets": plan["targets"]})],
        "pick@2": [("ok", {"targets": [{"id": "srv-8443", "address": "192.168.10.7", "ports": "8443"}]})],
        "scan": [("ok", finding)],
        "consolidate@1": [("ok", consolidated_1)],
        "consolidate@2": [("ok", consolidated_2)],
        "report": [("ok", "# Inventário\n\n## 192.168.10.7\n\n| porta | serviço |\n|---|---|\n| 22/tcp | ssh |\n\nNão alcançado: printer")],
    }
    flow = Flow(tmp_path, raw, script, agents=agents, version=1)
    flow.start({"scope": SCOPE})
    gate = flow.pending()
    assert gate["tipo"] == "portao" and gate["titulo"] == "Approve the reconnaissance plan"
    assert gate["contexto"]["scope"] == SCOPE and gate["contexto"]["plan"]["targets"][0]["id"] == "srv"
    assert gate["contexto"]["escopo_de_rede"]["enderecos"] == 256
    assert flow.deps.provisioned[0] == {"run_id": flow.state()["run_id"], "image": "orcfactory-recon:0.1",
                                        "agents": ["recon-planner", "recon-scanner"], "scope": SCOPE}
    out = flow.resume({"action": "approve"}, operator="ana")
    assert out["estado_final"] == "concluída"
    scans = sorted(h["instancia"] for h in flow.state()["historico"] if h.get("tarefa") == "scan")
    assert scans == ["scan@1#0", "scan@1#1", "scan@2#0"]  # a 2ª volta varre só o ponto que faltou
    second_round = [t for _, k, t, a in flow.fakes.sent if k.endswith(":scan@2#0")][0]
    assert "192.168.10.7" in second_round and "rounds/2/findings/srv-8443.json" in second_round
    assert [a for _, k, _, a in flow.fakes.sent if ":scan@" in k] == ["recon-scanner"] * 3
    ws = flow.run_dir() / "workspace"
    assert json.loads((ws / "rounds/1/findings/srv.json").read_text())["hosts"][0]["ports"][0]["evidence"]
    md = (flow.run_dir() / "report.md").read_text()
    assert "**Escopo de rede:** `192.168.10.0/24`" in md and "por **ana**" in md and "Não alcançado: printer" in md


def test_recon_image_has_no_exploitation_tools():
    from factory.config import DOCKER_DIR

    text = (DOCKER_DIR / "Dockerfile.recon").read_text()
    installs = [line for line in text.splitlines() if "apt-get install" in line]
    assert installs and all("nmap dnsutils" in line for line in installs)
    for tool in ("hydra", "medusa", "metasploit", "sqlmap", "nikto", "john", "hashcat", "ncrack", "masscan"):
        assert tool not in text.lower()
