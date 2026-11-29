"""Execução em segundo plano, eventos, pedidos de decisão, retomada e parada (tarefas 6.2 a 6.5)."""

import time

import pytest

from factory import stops
from factory.product import PreReview

from graph_support import FakeProduct, applies, proposes, verdict_text

pytestmark = pytest.mark.postgres

APPROVED = ("text", verdict_text("aprovada"))


class Crash(BaseException):
    """Morte do processo no meio de um nó: nenhum `except Exception` do servidor a intercepta."""


def methods(events):
    return [e["method"] for e in events]


def data(events, method):
    return [e["params"]["data"] for e in events if e["method"] == method]


# --- duas frentes ao mesmo tempo e erro num nó (6.2) ---------------------------------------------------

def test_two_fronts_run_at_the_same_time_without_mixing_events(live):
    site = live({"propose": [("wait_stop", 20), ("wait_stop", 20)]})
    a, b = site.start(), site.start(headers=site.as_user("bruno"))
    deadline = time.monotonic() + 30
    while site.fake.calls.count("propose") < 2:  # as duas estão dentro do acompanhamento ao mesmo tempo
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert site.thread(a)["status"] == "busy" and site.thread(b)["status"] == "busy"
    assert site.ctx.executor.active() == 2
    for t in (a, b):
        stops.request(t)
    pa, pb = site.pending(a), site.pending(b)
    assert pa["kind"] == pb["kind"] == "falha_etapa" and pa["interrupt_id"] != pb["interrupt_id"]

    runs = {t: site.ctx.store.last_run(t) for t in (a, b)}
    assert runs[a]["started_by"] == "ana" and runs[b]["started_by"] == "bruno"
    for t in (a, b):
        events = site.events(t)
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        run_id = runs[t]["run_id"]
        assert {d.get("run_id") for d in data(events, "lifecycle")} == {run_id}
        assert [d["event"] for d in data(events, "lifecycle")] == ["started", "running", "interrupted"]
        starts = [d["name"] for d in data(events, "tasks") if d["event"] == "start"]
        assert starts == ["validar_entrada", "provisionar", "dev_preparar", "dev_enviar", "dev_acompanhar", "humano_falha"]
        assert data(events, "custom") == [{"etapa": "propose", "tipo": "ferramenta", "ferramenta": "bash"}]
        # O evento final só sai com a execução já fechada no banco e o pedido de decisão publicado.
        assert methods(events)[-2:] == ["input.requested", "lifecycle"]
    with site.ctx.store.pool.connection() as conn:
        rows = conn.execute("SELECT thread_id, run_id FROM events WHERE run_id IS NOT NULL GROUP BY 1, 2").fetchall()
    assert {(r["thread_id"], r["run_id"]) for r in rows} == {(t, runs[t]["run_id"]) for t in (a, b)}
    # A autoria de quem iniciou chega aos nós: a decisão seguinte é de quem responde.
    site.respond(b, pb["interrupt_id"], {"decisao": "abandonar"}, headers=site.as_user("ana"))
    ended = site.wait(b, "idle")
    decision = [h for h in ended["values"]["historico"] if h["tipo"] == "decisao"][0]
    assert decision["autor"] == "ana" and decision["autor_id"] == "id-ana"
    assert ended["final_state"] == "falha" and ended["summary"]["iniciada_por"] == "bruno"


def test_node_exception_leaves_the_thread_in_error_and_it_can_be_retried(live):
    class Flaky(FakeProduct):
        fail = True

        def prereview(self, *a, **kw):
            if self.fail:
                raise RuntimeError("o gateway caiu no meio da pré-revisão")
            return PreReview("alinhada", [])

    product = Flaky()
    site = live({"propose": [("ok", proposes)]}, product)
    t = site.start()
    thread = site.wait(t, "error")
    assert "o gateway caiu no meio da pré-revisão" in thread["error"] and "RuntimeError" in thread["error"]
    run = site.ctx.store.last_run(t)
    assert run["status"] == "error" and run["error"] == thread["error"]
    last = site.events(t)[-1]
    assert last["method"] == "lifecycle" and last["params"]["data"]["event"] == "failed"
    assert "o gateway caiu" in last["params"]["data"]["error"]

    again = site.command(t, "run.start", {"assistant_id": "frente", "input": {"item": "x", "resumo_decisoes": "",
                                                                                "repositorio": "toy"}})
    assert again.status_code == 409 and "sem input" in again.json()["message"]
    product.fail = False
    assert site.command(t, "run.start", {}).status_code == 200  # retoma do último checkpoint
    assert site.pending(t)["kind"] == "aprovacao_specs"
    assert site.fake.keys().count(site.fake.keys()[0]) == 1 and site.fake.calls.count("propose") == 1
    assert site.ctx.store.last_run(t)["kind"] == "retry"


# --- pedido e resposta de decisão (6.3) ----------------------------------------------------------------

def test_approval_publishes_request_and_answer_before_the_next_run(live):
    site = live({"propose": [("ok", proposes)], "apply": [("ok", applies)], "revisao": [APPROVED]})
    t = site.start()
    pending = site.pending(t)
    before = site.events(t)
    (requested,) = data(before, "input.requested")
    assert requested["interrupt_id"] == pending["interrupt_id"]
    assert requested["payload"]["tipo"] == "aprovacao_specs"
    assert [a["id"] for a in requested["payload"]["acoes"]] == ["aprovar", "ajustar", "rejeitar"]
    assert requested["payload"]["acoes"][1]["campos"][0] == {"nome": "orientacao", "rotulo": "O que mudar nas specs",
                                                            "tipo": "texto", "obrigatorio": True}
    assert methods(before)[-2:] == ["input.requested", "lifecycle"]

    assert site.respond(t, pending["interrupt_id"], {"decisao": "aprovar"}, headers=site.as_user("bruno")).status_code == 200
    ended = site.wait(t, "idle")
    after = site.events(t, since=before[-1]["seq"])
    assert after[0]["method"] == "input.answered"
    assert after[0]["params"]["data"] == {"interrupt_ids": [pending["interrupt_id"]], "by": "bruno"}
    assert [d["event"] for d in data(after, "lifecycle")] == ["started", "running", "completed"]
    assert methods(after).index("input.answered") < methods(after).index("lifecycle") < methods(after).index("tasks")
    assert ended["final_state"] == "pronta para integrar" and ended["interrupts"] == []
    assert ended["ended_at"] and ended["summary"]["estado_final"] == "pronta para integrar"
    row = site.ctx.store.get_interrupt(t, pending["interrupt_id"])
    assert (row["status"], row["answered_by"], row["answered_by_sub"]) == ("answered", "bruno", "id-bruno")
    assert row["answered_at"] is not None


# --- retomada na subida (6.4) --------------------------------------------------------------------------

def test_restart_in_the_middle_of_a_step_follows_the_same_session_with_one_send(live):
    site = live({"propose": [("ok", proposes), ("ok", proposes)], "apply": [("crash", Crash()), ("ok", applies)],
                 "revisao": [APPROVED]})
    paused, crashing = site.start(), site.start(headers=site.as_user("bruno"))
    waiting = site.pending(paused)
    first = site.pending(crashing)
    assert site.respond(crashing, first["interrupt_id"], {"decisao": "aprovar"}, headers=site.as_user("bruno")).status_code == 200
    deadline = time.monotonic() + 30
    while "apply" not in site.fake.calls:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert site.ctx.executor.join(site.ctx.store.active_run(crashing)["run_id"], 10)  # a thread da execução morreu
    assert site.thread(crashing)["status"] == "busy"  # ...e a execução ficou marcada como em andamento
    apply_sends = [k for k in site.fake.keys() if ":apply:" in k]
    assert len(apply_sends) == 1

    site.restart()  # sobe de novo: nenhuma ação de operador
    ended = site.wait(crashing, "idle")
    assert ended["final_state"] == "pronta para integrar"
    assert [k for k in site.fake.keys() if ":apply:" in k] == apply_sends  # o comando do apply foi enviado uma vez só
    assert site.fake.calls.count("apply") == 2  # o acompanhamento, sim, foi refeito
    followed = {session for step, session in site.fake.followed if step == "apply"}
    assert followed == {ended["values"]["sessao_dev"]}  # ...na mesma sessão do agente, sem abrir outra
    run = site.ctx.store.last_run(crashing)
    assert run["status"] == "completed" and run["started_by"] == "bruno"
    step_after = [h for h in ended["values"]["historico"] if h["tipo"] == "etapa" and h["etapa"] == "apply"]
    assert [s["resultado"] for s in step_after] == ["concluida"]

    # A frente em pausa atravessou o reinício com o mesmo identificador e continua na mesma sessão.
    still = site.pending(paused)
    assert still["interrupt_id"] == waiting["interrupt_id"]
    sessions_before = list(site.fake.sessions)
    site.fake.script["apply"].append(("ok", applies))
    site.fake.script["revisao"].append(APPROVED)
    assert site.respond(paused, still["interrupt_id"], {"decisao": "aprovar"}).status_code == 200
    done = site.wait(paused, "idle")
    assert done["final_state"] == "pronta para integrar"
    dev_session = done["values"]["sessao_dev"]
    assert dev_session in sessions_before
    assert {s for s, k, *_ in site.fake.sent if k.startswith(done["values"]["run_id"]) and ":revisao:" not in k} == {dev_session}
    assert site.fake.provisioned.count(done["values"]["run_id"]) == 1


def test_second_instance_on_the_same_database_is_refused(live):
    from factory.server import db, startup

    site = live({})
    with pytest.raises(db.InstanceActive, match="instância ativa"):
        startup.build_context(site.ctx.settings, deps=site.deps)
    assert site.http.get("/health").json() == {"ok": True}  # a primeira continua servindo


def test_second_instance_by_the_command_exits_without_resuming_anything(live, monkeypatch, capsys):
    import uvicorn

    from factory.server import startup

    site = live({"propose": [("ok", proposes)], "apply": [("wait_stop", 20)]})
    t = site.start()
    site.respond(t, site.pending(t)["interrupt_id"], {"decisao": "aprovar"})
    assert site.fake.waiting.wait(30)  # uma etapa em andamento, que uma retomada tentaria acompanhar de novo
    calls, sessions, runs = list(site.fake.calls), list(site.fake.sessions), site.ctx.store.running_runs()
    opened = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: opened.append(kw))

    assert startup.serve(settings=site.ctx.settings) == 2
    assert "instância ativa" in capsys.readouterr().err and opened == []
    assert site.fake.calls == calls and site.fake.sessions == sessions and site.fake.followed.count(("apply", sessions[0])) == 1
    assert [r["run_id"] for r in site.ctx.store.running_runs()] == [r["run_id"] for r in runs]
    assert site.thread(t)["status"] == "busy"
    site.http.post(f"/runs/{runs[0]['run_id']}/cancel")  # deixa a etapa terminar antes de o teste acabar
    site.wait(t, "interrupted")


# --- parada de etapa (6.5) -----------------------------------------------------------------------------

def test_cancel_during_apply_asks_for_the_failure_decision_in_seconds(live):
    site = live({"propose": [("ok", proposes)], "apply": [("wait_stop", 30), ("wait_stop", 2)]})
    t = site.start()
    site.respond(t, site.pending(t)["interrupt_id"], {"decisao": "aprovar"})
    assert site.fake.waiting.wait(30)  # o apply está em andamento
    time.sleep(0.2)
    run_id = site.ctx.store.active_run(t)["run_id"]
    asked = time.monotonic()
    cancel = site.http.post(f"/runs/{run_id}/cancel", headers=site.as_user("bruno"))
    assert cancel.status_code == 200 and cancel.json() == {"run_id": run_id, "status": "cancel_requested"}
    pending = site.pending(t)
    assert time.monotonic() - asked < 5
    assert pending["kind"] == "falha_etapa"
    assert pending["payload"]["contexto"]["causa"] == "interrompida pelo operador"
    assert pending["payload"]["contexto"]["resultado"] == "interrompida"
    assert site.fake.aborted == ["apply"] and site.fake.torn_down == []
    asked_by = [d for d in data(site.events(t), "custom") if d.get("tipo") == "parada_pedida"]
    assert asked_by == [{"tipo": "parada_pedida", "autor": "bruno", "autor_id": "id-bruno"}]

    # O pedido antigo não vale para a execução seguinte da mesma thread: o apply seguinte roda até o fim dele.
    assert not stops.requested(t)
    site.fake.waiting.clear()
    site.respond(t, pending["interrupt_id"], {"decisao": "tentar_de_novo"})
    again = site.pending(t)
    assert again["payload"]["contexto"]["resultado"] == "tempo_esgotado"  # terminou sozinho, sem ser interrompido
    assert site.fake.aborted == ["apply"]


def test_cancel_without_a_running_execution_is_refused(live):
    site = live({"propose": [("ok", proposes)]})
    t = site.start()
    pending = site.pending(t)
    run_id = site.ctx.store.last_run(t)["run_id"]
    refused = site.http.post(f"/runs/{run_id}/cancel")
    assert refused.status_code == 409 and "não há etapa em andamento" in refused.json()["message"]
    assert site.http.post("/runs/nao-existe/cancel").status_code == 404
    assert site.pending(t)["interrupt_id"] == pending["interrupt_id"] and not stops.requested(t)
