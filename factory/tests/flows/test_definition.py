"""Formato dos fluxos declarados: documentos, parâmetros, expressões e regras do grafo (spec flow-definition)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from factory.flows import expr, model
from factory.flows.model import FlowValidationError

BUILTIN = Path(model.__file__).resolve().parent / "builtin"


def agent_doc(name: str = "recon-scanner", **spec) -> dict:
    return {"apiVersion": "orcstrator/v1alpha1", "kind": "Agent", "metadata": {"name": name},
            "spec": {"systemPrompt": "faça", "model": "recon-scanner", "budgetUsd": 1.0, **spec}}


def template(tasks: list[dict], params: list[dict] | None = None, **sandbox) -> dict:
    return {"apiVersion": "orcstrator/v1alpha1", "kind": "FlowTemplate", "metadata": {"name": "t"},
            "spec": {"arguments": {"parameters": params or [{"name": "scope", "type": "cidr", "required": True}]},
                     "sandbox": {"image": "img:1", **sandbox}, "tasks": tasks}}


def agent_task(name: str, deps: list[str] | None = None, prompt: str = "faça", ref: str = "a1", out: str | None = None) -> dict:
    return {"name": name, "dependencies": deps or [],
            "agent": {"ref": ref, "prompt": prompt, "output": {"file": out or f"{name}.json"}}}


def errors_of(source, **kw) -> list[dict]:
    with pytest.raises(FlowValidationError) as exc:
        model.parse(source, **kw)
    return exc.value.errors


def messages(errors: list[dict]) -> str:
    return " | ".join(f"{e['path']}: {e['message']}" for e in errors)


# --- documentos -------------------------------------------------------------------------------------
def test_recognized_documents():
    doc = model.parse(yaml.safe_dump(template([agent_task("plan")]) | {"metadata": {"name": "network-recon"}}))
    assert isinstance(doc, model.FlowTemplateDoc) and doc.metadata.name == "network-recon"
    agent = model.parse(agent_doc())
    assert isinstance(agent, model.AgentDoc) and agent.spec.tools.bash == "allow" and agent.spec.tools.webfetch == "deny"


def test_unknown_kind():
    errs = errors_of({**agent_doc(), "kind": "Workflow"})
    assert errs == [{"path": "kind", "message": "`Workflow` não é um tipo aceito; use FlowTemplate ou Agent"}]


def test_unknown_api_version():
    assert errors_of({**agent_doc(), "apiVersion": "argoproj.io/v1alpha1"})[0]["path"] == "apiVersion"


def test_name_must_be_kebab_case():
    errs = errors_of(agent_doc(name="Recon Scanner"))
    assert errs[0]["path"] == "metadata.name" and "kebab-case" in errs[0]["message"]


def test_agent_without_budget():
    doc = agent_doc()
    del doc["spec"]["budgetUsd"]
    assert errors_of(doc) == [{"path": "spec.budgetUsd", "message": "campo obrigatório"}]


def test_agent_with_zero_budget_and_unknown_tool():
    doc = agent_doc(budgetUsd=0, tools={"bash": "allow", "telnet": "allow"})
    found = messages(errors_of(doc))
    assert "spec.budgetUsd: precisa ser maior que 0" in found and "spec.tools.telnet: campo desconhecido" in found


def test_yaml_syntax_error_has_line():
    errs = errors_of("apiVersion: orcstrator/v1alpha1\nkind: [Agent\n")
    assert errs[0]["path"] == "" and "linha" in errs[0]["message"]


# --- parâmetros -------------------------------------------------------------------------------------
def test_parameter_default_is_used():
    doc = model.parse(template([agent_task("plan")], params=[
        {"name": "scope", "type": "cidr", "required": True},
        {"name": "objective", "type": "string", "default": "inventário"}]))
    assert model.resolve_arguments(doc, {"scope": "192.168.10.0/24"}) == {"scope": "192.168.10.0/24", "objective": "inventário"}


def test_cidr_is_normalized_and_bare_ip_is_a_host():
    doc = model.parse(template([agent_task("plan")]))
    assert model.resolve_arguments(doc, {"scope": "192.168.10.77/24"})["scope"] == "192.168.10.0/24"
    assert model.resolve_arguments(doc, {"scope": "192.168.10.77"})["scope"] == "192.168.10.77/32"


def test_invalid_cidr():
    doc = model.parse(template([agent_task("plan")]))
    with pytest.raises(FlowValidationError) as exc:
        model.resolve_arguments(doc, {"scope": "192.168.10.0/33"})
    assert exc.value.errors == [{"path": "arguments.scope", "message": "`192.168.10.0/33` não é um CIDR válido"}]


def test_required_parameter_missing_and_unknown_argument():
    doc = model.parse(template([agent_task("plan")]))
    with pytest.raises(FlowValidationError) as exc:
        model.resolve_arguments(doc, {"target": "x"})
    assert {e["message"] for e in exc.value.errors} == {
        "o template não declara o parâmetro `target`", "o parâmetro `scope` é obrigatório"}


def test_typed_parameters():
    doc = model.parse(template([agent_task("plan")], params=[
        {"name": "n", "type": "number"}, {"name": "b", "type": "boolean"}]))
    assert model.resolve_arguments(doc, {"n": 3, "b": False}) == {"n": 3, "b": False}
    with pytest.raises(FlowValidationError) as exc:
        model.resolve_arguments(doc, {"n": "3", "b": "sim"})
    assert len(exc.value.errors) == 2


def test_default_of_wrong_type_is_refused():
    errs = errors_of(template([agent_task("plan")], params=[{"name": "n", "type": "number", "default": "três"}]))
    assert errs[0]["path"].startswith("spec.arguments.parameters.0") and "número" in errs[0]["message"]


# --- tarefas ----------------------------------------------------------------------------------------
def test_valid_dependencies():
    doc = model.parse(template([agent_task("plan"), {"name": "approve-plan", "dependencies": ["plan"],
                                                    "gate": {"actions": [{"id": "approve"}]}}]))
    assert [t.kind for t in doc.spec.tasks] == ["agent", "gate"]


def test_cycle_between_tasks():
    errs = errors_of(template([agent_task("scan", ["aggregate"]), agent_task("aggregate", ["scan"])]))
    assert any("ciclo entre tarefas" in e["message"] and "scan" in e["message"] and "aggregate" in e["message"]
               for e in errs)


def test_missing_dependency():
    errs = errors_of(template([agent_task("plan", ["report"])]))
    assert errs == [{"path": "spec.tasks.0.dependencies.0", "message": "a tarefa `report` não existe neste nível"}]


def test_task_needs_exactly_one_kind():
    errs = errors_of(template([{"name": "x", "gate": {"actions": [{"id": "ok"}]},
                                "agent": {"ref": "a1", "prompt": "p", "output": {"file": "x.json"}}}]))
    assert "exatamente um tipo" in errs[0]["message"]


def test_duplicated_task_name():
    errs = errors_of(template([agent_task("plan"), agent_task("plan")]))
    assert any(e["message"] == "já existe uma tarefa `plan`" for e in errs)


def test_agent_reference():
    known = {"recon-planner"}
    model.parse(template([agent_task("plan", ref="recon-planner")]), agent_exists=known.__contains__)
    errs = errors_of(template([agent_task("plan", ref="recon-planer")]), agent_exists=known.__contains__)
    assert errs == [{"path": "spec.tasks.0.agent.ref", "message": "o agente `recon-planer` não está cadastrado"}]


def test_gate_with_actions_and_required_field():
    doc = model.parse(template([agent_task("plan"), {"name": "approve-plan", "dependencies": ["plan"], "gate": {
        "actions": [{"id": "approve"}, {"id": "adjust", "effect": {"rerun": "plan"},
                                        "fields": [{"name": "guidance", "type": "text", "required": True}]},
                    {"id": "reject", "effect": "reject"}]}}]))
    gate = doc.spec.tasks[1].gate
    assert [a.id for a in gate.actions] == ["approve", "adjust", "reject"] and gate.actions[1].fields[0].required


def test_rerun_must_target_an_earlier_task():
    errs = errors_of(template([{"name": "approve", "gate": {"actions": [{"id": "adjust", "effect": {"rerun": "plan"}}]}},
                               agent_task("plan", ["approve"])]))
    assert errs[0]["path"] == "spec.tasks.0.gate.actions.0.effect.rerun" and "antes do portão" in errs[0]["message"]


def test_repeat_without_limit():
    errs = errors_of(template([{"name": "rounds", "repeatUntil": {
        "condition": "{{ tasks.scan.outputs.complete }}", "tasks": [agent_task("scan")]}}]))
    assert errs == [{"path": "spec.tasks.0.repeatUntil.maxIterations", "message": "campo obrigatório"}]


def test_parallelism_zero():
    errs = errors_of(template([agent_task("plan"), {"name": "scan", "dependencies": ["plan"], "forEach": {
        "items": "{{ tasks.plan.outputs.targets }}", "as": "target", "parallelism": 0,
        "agent": {"ref": "a1", "prompt": "{{ target }}", "output": {"file": "f/{{ target.id }}.json"}}}}]))
    assert errs == [{"path": "spec.tasks.1.forEach.parallelism", "message": "precisa ser pelo menos 1"}]


def test_aggregate_depends_on_its_source():
    foreach = {"name": "scan", "forEach": {"items": "{{ workflow.parameters.scope }}", "as": "t", "agent": {
        "ref": "a1", "prompt": "{{ t }}", "output": {"file": "f/{{ t }}.json"}}}}
    agg = {"name": "aggregate", "dependencies": ["scan"], "aggregate": {"from": "scan", "agent": {
        "ref": "a1", "prompt": "{{ tasks.scan.outputs }}", "output": {"file": "c.json"}}}}
    doc = model.parse(template([foreach, agg]))
    assert doc.spec.tasks[1].aggregate.from_ == "scan"
    lonely = copy.deepcopy(agg)
    lonely["dependencies"] = []
    lonely["aggregate"]["agent"]["prompt"] = "junte"
    errs = errors_of(template([foreach, lonely]))
    assert errs[0]["path"] == "spec.tasks.1.aggregate.from" and "precisa depender de `scan`" in errs[0]["message"]


# --- expressões -------------------------------------------------------------------------------------
def test_parameter_in_prompt():
    model.parse(template([agent_task("plan", prompt="Escopo: {{ workflow.parameters.scope }}")]))


def test_output_of_a_later_task_is_refused():
    errs = errors_of(template([agent_task("plan", prompt="{{ tasks.aggregate.outputs }}"), agent_task("aggregate", ["plan"])]))
    assert errs == [{"path": "spec.tasks.0.agent.prompt",
                     "message": "{{ tasks.aggregate.outputs }}: `aggregate` não termina antes desta tarefa; declare a dependência"}]


def test_undeclared_parameter_and_bad_syntax():
    errs = errors_of(template([agent_task("plan", prompt="{{ workflow.parameters.alvo }} e {{ tasks..x }}")]))
    found = messages(errs)
    assert "o parâmetro `alvo` não está declarado" in found and "mal formada" in found


def test_gate_fields_and_action_are_referable():
    model.parse(template([agent_task("plan"), {"name": "ok", "dependencies": ["plan"], "gate": {"actions": [{"id": "go"}]}},
                          agent_task("report", ["ok"], prompt="{{ tasks.ok.action }} {{ tasks.ok.fields.guidance }}")]))
    errs = errors_of(template([{"name": "ok", "gate": {"actions": [{"id": "go"}]}},
                               agent_task("report", ["ok"], prompt="{{ tasks.ok.outputs }}")]))
    assert "use action ou fields" in errs[0]["message"]


def test_loop_iteration_only_inside_repeat():
    inner = agent_task("pick", out="rounds/{{ loop.iteration }}/t.json")
    model.parse(template([{"name": "rounds", "repeatUntil": {"condition": "{{ tasks.pick.outputs.done }}",
                                                             "maxIterations": 2, "tasks": [inner]}}]))
    errs = errors_of(template([agent_task("pick", out="rounds/{{ loop.iteration }}/t.json")]))
    assert errs[0]["message"] == "{{ loop.iteration }}: `loop` só existe dentro de um repeatUntil"


def test_inner_outputs_visible_after_the_block():
    block = {"name": "rounds", "repeatUntil": {"condition": "{{ not tasks.c.outputs.more }}", "maxIterations": 3,
                                               "tasks": [agent_task("c")]}}
    model.parse(template([block, agent_task("report", ["rounds"], prompt="{{ tasks.c.outputs }}")]))
    errs = errors_of(template([block, agent_task("report", prompt="{{ tasks.c.outputs }}")]))
    assert "declare a dependência" in errs[0]["message"]


def test_several_errors_at_once():
    errs = errors_of(template([agent_task("scan", ["aggregate"], ref="nao-existe"), agent_task("aggregate", ["scan"])]),
                     agent_exists=lambda n: n == "a1")
    found = messages(errs)
    assert "ciclo entre tarefas" in found and "spec.tasks.0.agent.ref: o agente `nao-existe` não está cadastrado" in found


# --- escopo e posições ------------------------------------------------------------------------------
def test_egress_from_cidr_parameter():
    model.parse(template([agent_task("plan")], egress="{{ workflow.parameters.scope }}"))


def test_egress_of_wrong_type():
    errs = errors_of(template([agent_task("plan")], params=[{"name": "scope", "type": "string"}],
                              egress="{{ workflow.parameters.scope }}"))
    assert errs == [{"path": "spec.sandbox.egress",
                     "message": "o parâmetro `scope` é do tipo string; o escopo precisa de um parâmetro do tipo cidr"}]


def test_positions_do_not_change_the_flow_and_unknown_are_ignored():
    a = template([agent_task("plan"), agent_task("report", ["plan"])])
    b = copy.deepcopy(a)
    b["spec"]["layout"] = {"positions": {"plan": {"x": 10, "y": 20}, "fantasma": {"x": 0, "y": 0}}}
    da, db = model.parse(a), model.parse(b)
    assert [(t.name, t.dependencies) for t in da.spec.tasks] == [(t.name, t.dependencies) for t in db.spec.tasks]


# --- forma canônica e esquema -----------------------------------------------------------------------
def test_canonical_round_trip_through_yaml():
    doc = model.parse((BUILTIN / "network-recon.yaml").read_text(), agent_exists=lambda n: True)
    again = model.parse(model.to_yaml(doc), agent_exists=lambda n: True)
    assert model.canonical(again) == model.canonical(doc) and model.content_hash(again) == model.content_hash(doc)


def test_document_schemas():
    from jsonschema import Draft202012Validator

    schemas = model.document_schemas()
    recon = yaml.safe_load((BUILTIN / "network-recon.yaml").read_text())
    Draft202012Validator(schemas["FlowTemplate"]).validate(recon)
    bad = copy.deepcopy(recon)
    bad["spec"]["tasks"][0] = {"name": "x", "script": {"run": "ls"}}
    assert list(Draft202012Validator(schemas["FlowTemplate"]).iter_errors(bad))
    Draft202012Validator(schemas["Agent"]).validate(yaml.safe_load((BUILTIN / "recon-scanner.yaml").read_text()))


# --- expressões em tempo de execução ----------------------------------------------------------------
def test_render_and_condition():
    ctx = {"workflow": {"parameters": {"scope": "10.0.0.0/24"}},
           "tasks": {"plan": {"outputs": {"targets": [{"id": "a"}], "done": False}}}, "target": {"id": "a"},
           "loop": {"iteration": 2}}
    assert expr.render("{{ tasks.plan.outputs.targets }}", ctx) == [{"id": "a"}]
    assert expr.render("alvo {{ target.id }} na volta {{ loop.iteration }}", ctx) == "alvo a na volta 2"
    assert expr.render("plano: {{ tasks.plan.outputs.targets }}", ctx) == 'plano: [{"id": "a"}]'
    assert expr.condition("{{ not tasks.plan.outputs.done }}", ctx) is True
    with pytest.raises(expr.ExprError):
        expr.condition("{{ workflow.parameters.scope }}", ctx)
    with pytest.raises(expr.ExprError, match="não resolve"):
        expr.render("{{ tasks.plan.outputs.nada }}", ctx)


# --- exemplos do README (4.4) -----------------------------------------------------------------------
def test_readme_examples_are_valid():
    import re

    from factory.config import FACTORY_DIR

    text = (FACTORY_DIR / "README.md").read_text()
    section = text.split("## Fluxos declarados")[1].split("\n## ")[0]
    blocks = [yaml.safe_load(b) for b in re.findall(r"```yaml\n(.*?)```", section, re.S)]
    assert [b["kind"] for b in blocks] == ["Agent", "FlowTemplate"]
    agent = model.parse(blocks[0])
    flow = model.parse(blocks[1], agent_exists={agent.metadata.name}.__contains__)
    assert [t.kind for t in flow.spec.tasks] == ["agent", "gate", "agent"]
    assert model.resolve_arguments(flow, {"topic": "notas"}) == {"topic": "notas"}
