"""Tradução da execução do grafo em eventos do protocolo (tarefa 6.1), com as dependências falsas."""

import shutil

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from factory.graph.build import build_graph
from factory.product import PreReview
from factory.server.events import RunStream

from graph_support import FakeDeps, FakeProduct, FakeServer, make_target, proposes

pytestmark = pytest.mark.skipif(shutil.which("openspec") is None, reason="CLI openspec não instalado")

ITEM = "---\nid: item-1\ntitle: Marcar tarefa como concluída\n---\n\nAdicionar o comando `done <id>`.\n"
UNTIL_APPROVAL = ["validar_entrada", "provisionar", "dev_preparar", "dev_enviar", "dev_acompanhar", "commit",
                  "produto_prerevisao", "humano_specs"]


def run(tmp_path, script, product=None):
    graph = build_graph(FakeDeps(FakeServer(script=script), tmp_path / "runs", product), checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "t-eventos", "operador": {"usuario": "ana", "sub": "id-ana"}}}
    seen_values = []
    stream = RunStream(graph, {"item": ITEM, "resumo_decisoes": "", "repositorio": str(make_target(tmp_path))}, config,
                       run_id="run-1", on_values=seen_values.append)
    return list(stream), stream.result, seen_values


def test_front_until_approval_yields_node_progress_and_interrupted(tmp_path):
    events, result, seen_values = run(tmp_path, {"propose": [("ok", proposes)]})
    assert {e["method"] for e in events} == {"lifecycle", "tasks", "custom"}
    for e in events:
        assert set(e) == {"method", "params"} and set(e["params"]) == {"namespace", "timestamp", "data"}
        assert e["params"]["namespace"] == [] and isinstance(e["params"]["timestamp"], int)

    assert events[0]["params"]["data"] == {"event": "running", "run_id": "run-1"}
    assert events[-1]["params"]["data"] == {"event": "interrupted", "run_id": "run-1"}
    assert [e["method"] for e in events].count("lifecycle") == 2

    tasks = [e["params"]["data"] for e in events if e["method"] == "tasks"]
    assert [t["name"] for t in tasks if t["event"] == "start"] == UNTIL_APPROVAL
    assert [t["name"] for t in tasks if t["event"] == "result"] == UNTIL_APPROVAL
    by_id = {}
    for t in tasks:  # cada nó começa antes de terminar, com o mesmo identificador
        by_id.setdefault(t["id"], []).append(t["event"])
    assert all(v == ["start", "result"] for v in by_id.values()) and len(by_id) == len(UNTIL_APPROVAL)
    assert all(t["error"] is None for t in tasks if t["event"] == "result")
    assert "input" not in tasks[0] and "result" not in tasks[1]  # o estado não viaja nos eventos de nó

    custom = [e["params"]["data"] for e in events if e["method"] == "custom"]
    assert custom == [{"etapa": "propose", "tipo": "ferramenta", "ferramenta": "bash"}]
    order = [(e["method"], e["params"]["data"].get("name"), e["params"]["data"].get("event")) for e in events]
    assert order.index(("tasks", "dev_acompanhar", "start")) < order.index(("custom", None, None)) \
        < order.index(("tasks", "dev_acompanhar", "result"))

    assert result.status == "interrupted" and result.error is None
    (pending,) = result.interrupts
    assert pending["interrupt_id"] == tasks[-1]["interrupts"][0] and len(pending["interrupt_id"]) == 32
    assert pending["payload"]["tipo"] == "aprovacao_specs"
    assert [a["id"] for a in pending["payload"]["acoes"]] == ["aprovar", "ajustar", "rejeitar"]
    assert result.values["etapa"] == "propose" and seen_values[-1]["etapa"] == "propose"
    assert all("__interrupt__" not in v for v in seen_values)


def test_front_that_ends_yields_completed(tmp_path):
    # Um item inválido encerra a frente em "falha" sem provisionar: a execução termina "completed".
    graph = build_graph(FakeDeps(FakeServer(), tmp_path / "runs2"), checkpointer=InMemorySaver())
    stream = RunStream(graph, {"item": "sem front matter", "resumo_decisoes": "", "repositorio": "/nao/existe"},
                       {"configurable": {"thread_id": "t-fim"}}, run_id="run-2")
    events = list(stream)
    assert events[-1]["params"]["data"] == {"event": "completed", "run_id": "run-2"}
    assert stream.result.status == "completed" and stream.result.interrupts == []
    assert stream.result.values["estado_final"] == "falha"
    names = [e["params"]["data"]["name"] for e in events if e["method"] == "tasks" and e["params"]["data"]["event"] == "start"]
    assert names == ["validar_entrada", "encerrar"]


def test_node_exception_yields_failed_with_the_message(tmp_path):
    class Broken(FakeProduct):
        def prereview(self, *a, **kw):
            raise RuntimeError("o gateway caiu no meio da pré-revisão")

    events, result, _ = run(tmp_path, {"propose": [("ok", proposes)]}, Broken())
    last = events[-1]["params"]["data"]
    assert last["event"] == "failed" and "o gateway caiu" in last["error"] and "RuntimeError" in last["error"]
    assert result.status == "failed" and result.error == last["error"]
    failed = [e["params"]["data"] for e in events if e["method"] == "tasks" and e["params"]["data"].get("error")]
    assert [t["name"] for t in failed] == ["produto_prerevisao"]


def test_run_over_the_time_limit_fails(tmp_path):
    graph = build_graph(FakeDeps(FakeServer(script={"propose": [("ok", proposes)]}), tmp_path / "runs"),
                        checkpointer=InMemorySaver())
    stream = RunStream(graph, {"item": ITEM, "resumo_decisoes": "", "repositorio": str(make_target(tmp_path))},
                       {"configurable": {"thread_id": "t-limite"}}, run_id="run-3", timeout_s=0.0)
    events = list(stream)
    assert stream.result.status == "failed" and "limite de" in stream.result.error
    assert events[-1]["params"]["data"]["event"] == "failed"
