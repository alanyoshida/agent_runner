"""Motor de fluxos com dependências falsas (spec flow-execution; tarefas 6.1 a 6.7)."""

from __future__ import annotations

import json
import threading
import time

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from factory import stops
from flow_support import FakeAgents, Flow, agent_doc, agent_task, template_doc

PLAN_SCHEMA = {"type": "object", "required": ["targets"],
               "properties": {"targets": {"type": "array", "items": {"type": "object", "required": ["id"],
                                                                     "properties": {"id": {"type": "string"}}}}}}


def gate(name: str, deps: list[str], *, rerun: str | None = None, **extra) -> dict:
    actions = [{"id": "approve", "effect": "continue"}]
    if rerun:
        actions.append({"id": "adjust", "effect": {"rerun": rerun},
                        "fields": [{"name": "guidance", "type": "text", "required": True}]})
    actions.append({"id": "reject", "effect": "reject"})
    return {"name": name, "dependencies": deps, "gate": {"actions": actions, **extra}}


def foreach(name: str, deps: list[str], items: str, *, parallelism: int = 2, out: str = "f/{{ t.id }}.json") -> dict:
    return {"name": name, "dependencies": deps, "forEach": {
        "items": items, "as": "t", "parallelism": parallelism,
        "agent": {"ref": "a1", "prompt": "varra {{ t.id }}", "output": {"file": out}}}}


def kinds(flow: Flow, kind: str) -> list[dict]:
    return [h for h in flow.state()["historico"] if h["tipo"] == kind]


# --- compilação e ordem (6.1) ------------------------------------------------------------------------
def test_two_tasks_run_in_order_and_finish(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("report", ["plan"], out="report.md"), agent_task("plan")]),
                {"plan": [("ok", {"targets": []})], "report": [("ok", "# Relatório\n\ntudo certo")]})
    out = flow.start()
    assert out["estado_final"] == "concluída"
    assert [h["tarefa"] for h in kinds(flow, "tarefa")] == ["plan", "report"]
    assert flow.deps.torn_down == [out["run_id"]] and flow.deps.provisioned[0]["image"] == "img:1"
    assert (flow.run_dir() / "report.md").exists()


# --- tarefa de agente (6.2) --------------------------------------------------------------------------
def test_valid_output_is_available_to_the_next_task(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("plan", schema=PLAN_SCHEMA),
                                        agent_task("next", ["plan"], prompt="alvos: {{ tasks.plan.outputs.targets }}")]),
                {"plan": [("ok", {"targets": [{"id": "a"}]})], "next": [("ok", {"ok": True})]})
    flow.start()
    text = [t for _, k, t, _ in flow.fakes.sent if k.endswith(":next")][0]
    assert 'alvos: [{"id": "a"}]' in text and "Output file: `next.json`" in text
    assert flow.state()["outputs"]["plan"] == {"targets": [{"id": "a"}]}


def test_output_outside_the_schema_is_sent_back_with_the_error(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("plan", schema=PLAN_SCHEMA)]),
                {"plan": [("ok", {"alvos": []}), ("ok", {"targets": [{"id": "a"}]})]})
    out = flow.start()
    assert out["estado_final"] == "concluída"
    keys = flow.fakes.keys()
    assert keys == [f"{out['run_id']}:plan", f"{out['run_id']}:plan:retomada1"]
    fix = flow.fakes.sent[1][2]
    assert "'targets' is a required property" in fix and "`(raiz)`" in fix and flow.fakes.sent[1][3] == "a1"


def test_out_of_scope_address_is_refused(tmp_path):
    schema = {"type": "object", "properties": {"address": {"type": "string", "format": "x-in-scope"}}}
    params = [{"name": "scope", "type": "cidr", "required": True}]
    flow = Flow(tmp_path, template_doc([agent_task("plan", schema=schema)], params, egress="{{ workflow.parameters.scope }}"),
                {"plan": [("ok", {"address": "10.0.0.5"}), ("ok", {"address": "192.168.10.7"})]})
    out = flow.start({"scope": "192.168.10.0/24"})
    assert out["estado_final"] == "concluída" and flow.deps.provisioned[0]["scope"] == "192.168.10.0/24"
    assert "'10.0.0.5' está fora do escopo autorizado 192.168.10.0/24" in flow.fakes.sent[1][2]


def test_stale_output_is_removed_before_the_first_send(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("plan", schema=PLAN_SCHEMA)]), {"plan": [("noop",)]})
    stale = tmp_path / "runs"
    run_ws = None

    def provision(run_id, **kw):
        nonlocal run_ws
        sb = type(flow.deps).provision(flow.deps, run_id, **kw)
        (sb.workspace / "plan.json").write_text(json.dumps({"targets": []}))  # sobra de antes
        run_ws = sb.workspace
        return sb

    flow.deps.provision = provision
    flow.start()
    pending = flow.pending()
    assert pending["tipo"] == "falha_tarefa" and "não existe" in pending["contexto"]["causa"]
    assert stale.exists() and not (run_ws / "plan.json").exists()


def test_retry_after_failure_continues_the_same_session(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("report", out="report.md")]),
                {"report": [("timeout",), ("ok", "# pronto")]})
    flow.start()
    pending = flow.pending()
    assert pending["tipo"] == "falha_tarefa" and pending["contexto"]["resultado"] == "tempo_esgotado"
    assert [a["id"] for a in pending["acoes"]] == ["retry", "abort"]
    out = flow.resume({"decisao": "retry", "orientacao": "seja breve"}, operator="ana")
    assert out["estado_final"] == "concluída"
    (s1, k1, _, _), (s2, k2, text, _) = flow.fakes.sent
    assert s1 == s2 and k2 == f"{k1}:tentativa1" and "seja breve" in text
    decision = kinds(flow, "decisao")[0]
    assert decision["autor"] == "ana" and decision["interrupcao"] == "falha_tarefa"


def test_abort_keeps_outputs_in_the_run_folder(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("plan"), agent_task("report", ["plan"], out="report.md")]),
                {"plan": [("ok", {"x": 1})], "report": [("erro", "o modelo caiu")]})
    flow.start()
    out = flow.resume({"decisao": "abort"})
    assert out["estado_final"] == "abortada" and "o modelo caiu" in out["causa"]
    assert json.loads((flow.run_dir() / "workspace" / "plan.json").read_text()) == {"x": 1}
    assert flow.deps.torn_down


def test_invalid_answer_to_a_failure_is_refused(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("plan")]), {"plan": [("timeout",), ("ok", {})]})
    flow.start()
    flow.resume({"decisao": "talvez"})
    assert flow.pending()["resposta_recusada"] == "responda com a ação retry ou abort"


# --- portão (6.3) ------------------------------------------------------------------------------------
def test_gate_approval_continues(tmp_path):
    params = [{"name": "scope", "type": "cidr", "required": True}]
    flow = Flow(tmp_path, template_doc([agent_task("plan"), gate("approve-plan", ["plan"], context={"plan": "{{ tasks.plan.outputs }}"}),
                                        agent_task("report", ["approve-plan"], out="report.md")],
                                       params, egress="{{ workflow.parameters.scope }}"),
                {"plan": [("ok", {"targets": ["a"]})], "report": [("ok", "# ok")]})
    flow.start({"scope": "192.168.10.0/24"})
    pending = flow.pending()
    assert pending["tipo"] == "portao" and pending["contexto"]["plan"] == {"targets": ["a"]}
    assert pending["contexto"]["escopo_de_rede"]["enderecos"] == 256
    assert [a["id"] for a in pending["acoes"]] == ["approve", "reject"]
    assert flow.resume({"action": "approve"}, operator={"usuario": "ana", "sub": "id-ana"})["estado_final"] == "concluída"
    d = kinds(flow, "decisao")[0]
    assert d["autor"] == "ana" and d["autor_id"] == "id-ana" and d["tarefa"] == "approve-plan"
    assert flow.state()["gates"]["approve-plan"]["action"] == "approve"


def test_gate_adjust_reruns_with_guidance_and_pauses_again(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("plan"), gate("approve-plan", ["plan"], rerun="plan")]),
                {"plan": [("ok", {"targets": ["a", "b"]}), ("ok", {"targets": ["a"]})]})
    flow.start()
    flow.resume({"action": "adjust"})
    assert "o campo `guidance` é obrigatório" in flow.pending()["resposta_recusada"]
    flow.resume({"action": "adjust", "guidance": "inclua só a faixa .32/28"})
    assert flow.pending()["tipo"] == "portao"
    assert flow.state()["outputs"]["plan"] == {"targets": ["a"]}
    _, key, text, _ = flow.fakes.sent[-1]
    assert key.endswith(":plan:tentativa1") and "inclua só a faixa .32/28" in text and "plan.json.previous" in text
    assert (flow.run_dir() / "workspace" / "plan.json.previous").exists()


def test_gate_rejection_ends_the_run(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("plan"), gate("approve-plan", ["plan"]),
                                        agent_task("report", ["approve-plan"])]), {"plan": [("ok", {})]})
    flow.start()
    out = flow.resume({"action": "reject"})
    assert out["estado_final"] == "rejeitada" and flow.deps.torn_down == [out["run_id"]]
    assert "report" not in flow.state()["outputs"]


# --- forEach (6.4) -----------------------------------------------------------------------------------
def scan_flow(tmp_path, script, *, n=4, parallelism=2, **kw):
    targets = [{"id": f"t{i}"} for i in range(n)]
    tasks = [agent_task("plan", schema=PLAN_SCHEMA), foreach("scan", ["plan"], "{{ tasks.plan.outputs.targets }}",
                                                             parallelism=parallelism),
             agent_task("report", ["scan"], prompt="achados: {{ tasks.scan.outputs }}", out="report.md")]
    return Flow(tmp_path, template_doc(tasks), {"plan": [("ok", {"targets": targets})], "report": [("ok", "# fim")], **script}, **kw)


def test_foreach_respects_parallelism(tmp_path):
    flow = scan_flow(tmp_path, {"scan": [("sleep_ok", 0.3, lambda inst, text: {"inst": inst})]}, n=6, parallelism=2)
    out = flow.start()
    assert out["estado_final"] == "concluída"
    assert flow.fakes.peak == 2
    assert sorted(o["inst"] for o in flow.state()["outputs"]["scan"]) == [f"scan#{i}" for i in range(6)]
    sessions = {s for s, k, _, _ in flow.fakes.sent if ":scan#" in k}
    assert len(sessions) == 6  # uma sessão por ramo


def test_foreach_with_empty_list(tmp_path):
    flow = scan_flow(tmp_path, {"scan": [("ok", {})]}, n=0)
    assert flow.start()["estado_final"] == "concluída"
    assert flow.state()["outputs"]["scan"] == [] and not any(":scan#" in k for k in flow.fakes.keys())


def test_one_target_down_does_not_stop_the_others(tmp_path):
    flow = scan_flow(tmp_path, {"scan": [("ok", lambda inst, t: {"inst": inst})], "scan#2": [("timeout",)]})
    flow.start()
    pending = flow.pending()
    assert pending["tipo"] == "falha_ramos" and pending["contexto"]["resumo"] == "3 de 4 concluídos"
    assert pending["contexto"]["falhas"] == [{"item": {"id": "t2"}, "resultado": "tempo_esgotado", "causa": "tempo esgotado"}]
    assert [a["id"] for a in pending["acoes"]] == ["retry-failed", "continue-without", "abort"]


def test_continue_without_the_failed(tmp_path):
    flow = scan_flow(tmp_path, {"scan": [("ok", lambda inst, t: {"inst": inst})], "scan#2": [("timeout",)]})
    flow.start()
    out = flow.resume({"decisao": "continue-without"}, operator="bruno")
    assert out["estado_final"] == "concluída"
    assert [o["inst"] for o in flow.state()["outputs"]["scan"]] == ["scan#0", "scan#1", "scan#3"]
    report_text = [t for _, k, t, _ in flow.fakes.sent if k.endswith(":report")][0]
    assert "scan#2" not in report_text
    md = (flow.run_dir() / "report.md").read_text()
    assert "## Ramos deixados de fora" in md and '{"id": "t2"}' in md and "tempo esgotado" in md


def test_retry_only_the_failed_branches(tmp_path):
    flow = scan_flow(tmp_path, {"scan": [("ok", lambda inst, t: {"inst": inst})],
                                "scan#2": [("timeout",), ("ok", {"inst": "scan#2", "again": True})]})
    flow.start()
    out = flow.resume({"decisao": "retry-failed"})
    assert out["estado_final"] == "concluída"
    branch_keys = [k for k in flow.fakes.keys() if ":scan#" in k]
    assert sorted(branch_keys) == sorted([f"{out['run_id']}:scan#{i}" for i in range(4)] + [f"{out['run_id']}:scan#2:tentativa1"])
    assert flow.state()["outputs"]["scan"][2] == {"inst": "scan#2", "again": True}


# --- repeatUntil e agregação (6.5) -------------------------------------------------------------------
def rounds_flow(tmp_path, consolidate: list[tuple], max_iterations=3):
    inner = [agent_task("pick", out="rounds/{{ loop.iteration }}/targets.json"),
             foreach("scan", ["pick"], "{{ tasks.pick.outputs.targets }}", out="rounds/{{ loop.iteration }}/f/{{ t.id }}.json"),
             {"name": "consolidate", "dependencies": ["scan"], "aggregate": {"from": "scan", "agent": {
                 "ref": "a1", "prompt": "volta {{ loop.iteration }}", "output": {"file": "rounds/{{ loop.iteration }}/c.json"}}}}]
    tasks = [{"name": "rounds", "repeatUntil": {"condition": "{{ tasks.consolidate.outputs.complete }}",
                                                "maxIterations": max_iterations, "tasks": inner}},
             agent_task("report", ["rounds"], prompt="{{ tasks.consolidate.outputs }}", out="report.md")]
    return Flow(tmp_path, template_doc(tasks), {
        "pick": [("ok", lambda inst, t: {"targets": [{"id": "x"}, {"id": "y"}]})],
        "scan": [("ok", lambda inst, t: {"inst": inst})],
        "consolidate": consolidate, "report": [("ok", "# fim")]})


def test_repeat_stops_when_the_condition_is_true(tmp_path):
    flow = rounds_flow(tmp_path, [("ok", {"complete": False}), ("ok", {"complete": True})])
    assert flow.start()["estado_final"] == "concluída"
    assert [h["voltas"] for h in kinds(flow, "repeticao")] == [2]
    ws = flow.run_dir() / "workspace"
    assert (ws / "rounds/1/c.json").exists() and (ws / "rounds/2/c.json").exists() and not (ws / "rounds/3").exists()
    insts = [h["instancia"] for h in kinds(flow, "tarefa") if h["tarefa"] == "scan"]
    assert sorted(insts) == ["scan@1#0", "scan@1#1", "scan@2#0", "scan@2#1"]


def test_max_iterations_reached_is_reported(tmp_path):
    flow = rounds_flow(tmp_path, [("ok", {"complete": False})], max_iterations=2)
    assert flow.start()["estado_final"] == "concluída"
    (rep,) = kinds(flow, "repeticao")
    assert rep == {"tipo": "repeticao", "bloco": "rounds", "voltas": 2, "maximo_atingido": True}
    assert "máximo de voltas atingido" in (flow.run_dir() / "report.md").read_text()


def test_aggregate_receives_the_branch_outputs(tmp_path):
    flow = rounds_flow(tmp_path, [("ok", {"complete": True})])
    flow.start()
    text = [t for _, k, t, _ in flow.fakes.sent if ":consolidate" in k][0]
    assert "Outputs of `scan` (2 item(s))" in text and '"inst": "scan@1#0"' in text and '"inst": "scan@1#1"' in text


# --- parada e retomada (6.6) -------------------------------------------------------------------------
def test_stop_with_several_branches_active(tmp_path):
    flow = scan_flow(tmp_path, {"scan": [("wait_stop", 10)], "scan#3": [("ok", {"inst": "scan#3"})]}, n=4, parallelism=4)
    stops.clear("t1")
    timer = threading.Timer(0.5, stops.request, args=("t1",))
    timer.start()
    try:
        flow.start()
    finally:
        stops.clear("t1")
    pending = flow.pending()
    assert pending["tipo"] == "falha_ramos" and pending["contexto"]["resumo"] == "1 de 4 concluídos"
    assert {f["causa"] for f in pending["contexto"]["falhas"]} == {"interrompida pelo operador"}
    assert sorted(flow.fakes.aborted) == ["scan#0", "scan#1", "scan#2"]


def test_restart_in_the_middle_of_the_foreach(tmp_path):
    saver = InMemorySaver()
    fakes = FakeAgents({"plan": [("ok", {"targets": [{"id": f"t{i}"} for i in range(4)]})], "report": [("ok", "# fim")],
                        "scan#0": [("ok", {"inst": 0})], "scan#1": [("ok", {"inst": 1})],
                        "scan#2": [("crash", RuntimeError("o processo morreu")), ("ok", {"inst": 2})],
                        "scan#3": [("crash", RuntimeError("o processo morreu")), ("ok", {"inst": 3})]})
    first = scan_flow(tmp_path, {}, saver=saver, fakes=fakes, parallelism=4)
    with pytest.raises(RuntimeError, match="o processo morreu"):
        first.start()
    second = scan_flow(tmp_path, {}, saver=saver, fakes=fakes, parallelism=4)  # outro "processo", mesmo checkpoint
    out = second.proceed()
    assert out["estado_final"] == "concluída"
    branch_sends = [k for k in fakes.keys() if ":scan#" in k]
    assert sorted(branch_sends) == sorted(f"{out['run_id']}:scan#{i}" for i in range(4))  # nenhum texto reenviado
    followed = [s for s in fakes.follows if s.startswith("scan#")]
    assert followed.count("scan#0") == 1 and followed.count("scan#1") == 1  # concluídos não voltaram a rodar
    assert followed.count("scan#2") == 2 and followed.count("scan#3") == 2
    assert [o["inst"] for o in second.state()["outputs"]["scan"]] == [0, 1, 2, 3]


# --- relatório (6.7) ---------------------------------------------------------------------------------
def test_report_of_a_finished_run(tmp_path):
    agents = {"recon-planner": agent_doc("recon-planner"), "recon-scanner": agent_doc("recon-scanner")}
    params = [{"name": "scope", "type": "cidr", "required": True}]
    tasks = [agent_task("plan", ref="recon-planner"), gate("approve-plan", ["plan"]),
             agent_task("report", ["approve-plan"], ref="recon-scanner", out="report.md")]
    flow = Flow(tmp_path, template_doc(tasks, params, egress="{{ workflow.parameters.scope }}") | {"metadata": {"name": "network-recon"}},
                {"plan": [("ok", {"targets": []})], "report": [("ok", "# Inventário\n\nHost 192.168.10.7: porta 22 aberta")]},
                agents=agents, version=3)
    flow.start({"scope": "192.168.10.0/24"})
    flow.resume({"action": "approve"}, operator="ana")
    md = (flow.run_dir() / "report.md").read_text()
    assert "**Template:** `network-recon` v3" in md
    assert "`recon-planner` v1, `recon-scanner` v1" in md and "`scope` = `192.168.10.0/24`" in md
    assert "**Estado final:** concluída" in md and "por **ana**" in md
    assert "| `recon-planner` | 0.0100 |" in md and "## Resultado" in md and "porta 22 aberta" in md
    data = json.loads((flow.run_dir() / "report.json").read_text())
    assert data["template_version"] == 3 and data["decisoes_humanas"][0]["autor"] == "ana"
    assert (flow.run_dir() / "final.json").exists()


def test_report_lists_contacted_and_blocked_destinations(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("report", out="report.md")]), {"report": [("ok", "# ok")]})
    flow.deps.egress_record = lambda run_id: {"contatados": ["192.168.10.7"], "bloqueados": ["1.1.1.1", "192.168.20.5"]}
    out = flow.start()
    md = (flow.run_dir() / "report.md").read_text()
    assert "**Destinos contatados (1):** `192.168.10.7`" in md and "**Destinos bloqueados (2):** `1.1.1.1`, `192.168.20.5`" in md
    assert json.loads((flow.run_dir() / "egress-registro.json").read_text())["contatados"] == ["192.168.10.7"]
    assert out["estado_final"] == "concluída"


def test_lab_networks_are_empty_by_default(tmp_path):
    from factory.config import Settings

    env = tmp_path / ".env"
    secrets = tmp_path / ".secrets.env"
    env.write_text("")
    secrets.write_text("LITELLM_MASTER_KEY=sk-teste\n")
    assert Settings.load(env, secrets).flow_lab_networks == ()
    env.write_text("FACTORY_FLOW_LAB_NETWORKS=lab-a, lab-b\n")
    assert Settings.load(env, secrets).flow_lab_networks == ("lab-a", "lab-b")


# --- lacunas apontadas pela conferência dos cenários (10.3) ------------------------------------------
def test_abort_on_branch_failure_ends_aborted(tmp_path):
    flow = scan_flow(tmp_path, {"scan": [("ok", lambda inst, t: {"inst": inst})], "scan#1": [("erro", "alvo recusou")]})
    flow.start()
    out = flow.resume({"decisao": "abort"})
    assert out["estado_final"] == "abortada" and "falha de ramos de `scan`" in out["causa"]
    ws = flow.run_dir() / "workspace"
    assert (ws / "f/t0.json").exists() and (ws / "f/t3.json").exists()  # as saídas já gravadas continuam
    assert "report" not in flow.state()["outputs"]
    md = (flow.run_dir() / "report.md").read_text()
    assert "**Estado final:** abortada (abortada depois da falha de ramos de `scan`)" in md


def test_refused_provisioning_ends_in_failure(tmp_path):
    from factory import sandbox as sbx

    flow = Flow(tmp_path, template_doc([agent_task("plan")]), {"plan": [("ok", {})]})
    flow.deps.provision_error = sbx.SandboxError("modelo sem preço no gateway: recon-planner")
    out = flow.start()
    assert out["estado_final"] == "falha" and "provisionamento recusado: modelo sem preço" in out["causa"]
    assert flow.fakes.sent == []
    assert "**Estado final:** falha (provisionamento recusado" in (flow.run_dir() / "report.md").read_text()


def test_abort_cause_is_in_the_report(tmp_path):
    flow = Flow(tmp_path, template_doc([agent_task("report", out="report.md")]), {"report": [("erro", "o modelo caiu")]})
    flow.start()
    flow.resume({"decisao": "abort"})
    md = (flow.run_dir() / "report.md").read_text()
    assert "abortada depois da falha de `report`: o modelo caiu" in md and "falha_tarefa `report`: abort" in md


def test_egress_that_cannot_be_recreated_becomes_a_failure_decision(tmp_path):
    from factory import sandbox as sbx

    flow = Flow(tmp_path, template_doc([agent_task("plan")]), {"plan": [("ok", {})]})
    flow.deps.open_error = sbx.SandboxError("a saída controlada não pôde ser recriada: o dono da rede foi perdido")
    flow.start()
    pending = flow.pending()
    assert pending["tipo"] == "falha_tarefa" and pending["contexto"]["resultado"] == "erro"
    assert "a saída controlada não pôde ser recriada" in pending["contexto"]["causa"]
    assert flow.fakes.sent == []  # nada foi enviado ao agente sem a saída


def test_report_groups_contiguous_addresses():
    from factory.flows.report import _ranges

    assert _ranges(["10.0.0.5", "10.0.0.3", "10.0.0.4", "10.0.0.9"]) == "`10.0.0.3`–`10.0.0.5`, `10.0.0.9`"
    assert _ranges([]) == ""
