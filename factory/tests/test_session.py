"""Driver de sessão reentrante (spec agent-session-driver), com API falsa."""

import pytest

from factory.session import (
    RESUME_TEXT,
    CheckResult,
    Outcome,
    SessionDriver,
    StepCounters,
    UnknownCommandError,
    message_id,
    send_suffix,
)
from fakes import SID, FakeAPI, FakeClock, ev, question_props

ok = lambda: CheckResult(True, "ok")  # noqa: E731
fail = lambda: CheckResult(False, "faltam tarefas")  # noqa: E731

IDLE = ev("session.idle")
DONE = [("assistant", "pronto"), IDLE]


def driver(api, tmp_path, clock=None, **kw):
    return SessionDriver(api, tmp_path / "events.jsonl", clock=clock or FakeClock(), poll_s=0.01, **kw)


def tool(n):
    return ev("message.part.updated", part={"id": f"prt_t{n}", "type": "tool", "tool": "bash", "sessionID": SID})


def tokens(n, inp):
    return ev("message.part.updated", part={"id": f"prt_s{n}", "type": "step-finish", "sessionID": SID,
                                            "tokens": {"input": inp, "output": 1, "cache": {"read": 0}}})


# --- IDs e envio idempotente (5.1) ---------------------------------------------------------------

def test_message_id_format_order_and_suffix():
    a = message_id("r1:propose:0", now_ms=1_000)
    b = message_id("r1:propose:0", now_ms=2_000)
    assert a.startswith("msg_") and len(a) == 4 + 12 + 14
    assert a < b  # crescente pelo tempo
    assert a.endswith(send_suffix("r1:propose:0")) and b.endswith(send_suffix("r1:propose:0"))
    assert send_suffix("r1:propose:0") != send_suffix("r1:propose:1")


def test_send_is_idempotent_by_key(tmp_path):
    api = FakeAPI([DONE])
    d = driver(api, tmp_path)
    assert d.send(SID, "r1:propose:0", "texto") is True
    assert d.send(SID, "r1:propose:0", "texto") is False
    assert len(api.sent) == 1
    assert d.send(SID, "r1:propose:1", "outro") is True
    assert len(api.sent) == 2


def test_expand_command_and_unknown(tmp_path):
    d = driver(FakeAPI(), tmp_path)
    assert d.expand_command("opsx-propose", "item X") == "PROPOSE: item X"
    with pytest.raises(UnknownCommandError, match="nao-existe"):
        d.expand_command("nao-existe")


# --- reconexão (5.2) ----------------------------------------------------------------------------

def test_reconnect_busy_follows_events_without_sending(tmp_path):
    api = FakeAPI()
    api.add_user(message_id("k"))
    api.state = "busy"
    api.run_steps([tool(1), ("assistant", "feito"), IDLE])
    result = driver(api, tmp_path).follow("apply", SID, check=ok, timeout_active_s=10, expect_send_key="k")
    assert result.outcome is Outcome.COMPLETED
    assert result.counters.tool_calls == 1
    assert api.sent == []


def test_reconnect_after_idle_checks_without_waiting(tmp_path):
    api = FakeAPI()
    api.add_user(message_id("k"))
    api.add_assistant("terminei")
    result = driver(api, tmp_path).follow("apply", SID, check=fail, timeout_active_s=10, expect_send_key="k")
    assert result.outcome is Outcome.INCOMPLETE
    assert result.detail == "faltam tarefas"
    assert result.counters.last_message == "terminei"
    assert api.sent == []


def test_reconnect_with_pending_question(tmp_path):
    api = FakeAPI()
    api.add_user(message_id("k"))
    api.state = "busy"
    api.run_steps([("question", question_props("que_9"))])
    result = driver(api, tmp_path).follow("propose", SID, check=ok, timeout_active_s=10, expect_send_key="k")
    assert result.outcome is Outcome.QUESTION
    assert result.question.request_id == "que_9"
    assert result.counters.questions[0]["request_id"] == "que_9"


def test_event_between_subscription_and_query_is_not_lost(tmp_path):
    """O evento chega depois da assinatura e antes da consulta: o status ainda diz 'busy', o evento está na fila."""
    api = FakeAPI()
    api.add_user(message_id("k"))
    api.state = "busy"
    api.q.put(IDLE)  # emitido logo depois da assinatura
    api.add_assistant("pronto")
    api.state = "busy"  # a consulta de status ainda vê 'busy' (corrida)

    def status_then_idle(_sid, calls=[]):
        calls.append(1)
        return "busy" if len(calls) == 1 else "idle"

    api.status = status_then_idle
    result = driver(api, tmp_path).follow("apply", SID, check=ok, timeout_active_s=10, expect_send_key="k")
    assert result.outcome is Outcome.COMPLETED


def test_idle_before_our_message_starts_is_ignored(tmp_path):
    """Um session.idle de antes da nossa mensagem não encerra a etapa."""
    api = FakeAPI()
    api.state = "busy"
    stale_idle = ev("session.idle")
    api.q.put(stale_idle)
    d = driver(api, tmp_path)
    api.script = [[tool(1), ("assistant", "ok"), IDLE]]
    d.send(SID, "k", "faça")
    result = d.follow("apply", SID, check=ok, timeout_active_s=10, expect_send_key="k")
    assert result.outcome is Outcome.COMPLETED
    assert result.counters.tool_calls == 1


def test_recheck_by_api_when_events_stop(tmp_path):
    api = FakeAPI()
    api.add_user(message_id("k"))
    api.state = "busy"
    d = driver(api, tmp_path, clock=FakeClock(step=1.0), recheck_s=3)

    calls = {"n": 0}
    real_status = api.status

    def status(sid):
        calls["n"] += 1
        if calls["n"] >= 2:
            if not any(m["info"]["role"] == "assistant" for m in api.msgs):
                api.add_assistant("ok")
            return "idle"
        return real_status(sid)

    api.status = status
    result = d.follow("apply", SID, check=ok, timeout_active_s=100, expect_send_key="k")
    assert result.outcome is Outcome.COMPLETED


# --- continuação depois de resposta externa (5.3) ---------------------------------------------

def test_continuation_accumulates_counters(tmp_path):
    api = FakeAPI([[tool(1), tokens(1, 10), ("question", question_props()), ev("question.asked", **question_props())],
                   [tool(2), tokens(2, 5), ("assistant", "fim"), IDLE]])
    d = driver(api, tmp_path)
    d.send(SID, "k", "faça")
    first = d.follow("propose", SID, check=ok, timeout_active_s=10, expect_send_key="k")
    assert first.outcome is Outcome.QUESTION
    saved = first.counters.to_dict()  # vai para o checkpoint do grafo

    assert d.answer(SID, "que_1", [["Mensal"]]) is True
    second = d.follow("propose", SID, check=ok, timeout_active_s=10, counters=StepCounters.from_dict(saved),
                      expect_send_key="k")
    assert second.outcome is Outcome.COMPLETED
    assert second.counters.tool_calls == 2
    assert second.counters.tokens["input"] == 15
    assert len(second.counters.questions) == 1
    assert api.replies == [("que_1", [["Mensal"]])]


def test_answer_to_question_no_longer_pending_is_not_sent(tmp_path):
    api = FakeAPI()
    d = driver(api, tmp_path)
    assert d.answer(SID, "que_velha", [["x"]]) is False
    assert api.replies == []


# --- classificação e retomadas -------------------------------------------------------------------

def test_resume_resolves_and_is_idempotent(tmp_path):
    checks = iter([CheckResult(False, "faltam"), CheckResult(True, "ok")])
    api = FakeAPI([DONE, DONE])
    d = driver(api, tmp_path)
    d.send(SID, "k", "faça")
    result = d.run("apply", SID, send_key="k", check=lambda: next(checks), timeout_active_s=10, max_resumes=2)
    assert result.outcome is Outcome.COMPLETED
    assert result.counters.resumes == 1
    assert [t for t, *_ in api.sent] == ["faça", RESUME_TEXT]
    # reexecução (ex.: reinício) com as mesmas contagens: não reenvia a retomada
    d.run("apply", SID, send_key="k", check=ok, timeout_active_s=10, max_resumes=2, counters=result.counters)
    assert len(api.sent) == 2


def test_resumes_exhausted(tmp_path):
    api = FakeAPI([DONE, DONE, DONE])
    d = driver(api, tmp_path)
    d.send(SID, "k", "faça")
    result = d.run("apply", SID, send_key="k", check=fail, timeout_active_s=10, max_resumes=2)
    assert result.outcome is Outcome.INCOMPLETE and result.counters.resumes == 2
    assert len(api.sent) == 3


def test_active_timeout_aborts(tmp_path):
    api = FakeAPI([[("busy",)]])
    d = driver(api, tmp_path, clock=FakeClock(step=1.0), recheck_s=1000)
    d.send(SID, "k", "faça")
    result = d.follow("apply", SID, check=ok, timeout_active_s=5, expect_send_key="k")
    assert result.outcome is Outcome.TIMEOUT
    assert api.aborted == [SID]


def test_permission_request_is_error(tmp_path):
    api = FakeAPI([[ev("permission.asked", permission="bash", patterns=["rm"])]])
    d = driver(api, tmp_path)
    d.send(SID, "k", "faça")
    result = d.follow("apply", SID, check=ok, timeout_active_s=10, expect_send_key="k")
    assert result.outcome is Outcome.ERROR and "permissão" in result.detail
    assert api.aborted == [SID]


def test_session_error_budget(tmp_path):
    err = ev("session.error", error={"name": "APIError", "data": {"message": "Budget has been exceeded!"}})
    api = FakeAPI([[err]])
    d = driver(api, tmp_path)
    d.send(SID, "k", "faça")
    result = d.follow("apply", SID, check=ok, timeout_active_s=10, expect_send_key="k")
    assert result.outcome is Outcome.ERROR and "Budget" in result.detail


def test_progress_reports_tool_name(tmp_path):
    seen = []
    api = FakeAPI([[tool(1), ("assistant", "ok"), IDLE]])
    d = driver(api, tmp_path, progress=seen.append)
    d.send(SID, "k", "faça")
    d.follow("apply", SID, check=ok, timeout_active_s=10, expect_send_key="k")
    assert {"etapa": "apply", "tipo": "ferramenta", "ferramenta": "bash"} in seen


# --- interrupção pelo operador (change add-run-server-and-panel, 3.3) ------------------------------

def test_stop_request_aborts_and_keeps_counters(tmp_path):
    api = FakeAPI([[("busy",), tool(1), tokens(1, 100)]])
    d = driver(api, tmp_path, clock=FakeClock(step=1.0), recheck_s=1000)
    d.send(SID, "k", "faça")
    answers = iter([False, False, True])
    result = d.follow("apply", SID, check=ok, timeout_active_s=1000, expect_send_key="k", should_stop=lambda: next(answers))
    assert result.outcome is Outcome.STOPPED and result.detail == "interrompida pelo operador"
    assert api.aborted == [SID]
    assert result.counters.tool_calls == 1 and result.counters.tokens["input"] == 100
    assert result.counters.active_s > 0


def test_stop_request_returns_soon_with_real_clock(tmp_path):
    import threading
    import time

    api = FakeAPI([[("busy",)]])
    d = SessionDriver(api, tmp_path / "events.jsonl", poll_s=0.05, recheck_s=1000)
    d.send(SID, "k", "faça")
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    started = time.monotonic()
    result = d.follow("apply", SID, check=ok, timeout_active_s=1000, expect_send_key="k", should_stop=stop.is_set)
    elapsed = time.monotonic() - started
    assert result.outcome is Outcome.STOPPED and api.aborted == [SID]
    assert 0.2 <= elapsed < 1.0
    assert 0.15 < result.counters.active_s < 1.0


def test_stopped_step_is_not_resumed(tmp_path):
    api = FakeAPI([[("busy",)]])
    d = driver(api, tmp_path, clock=FakeClock(step=1.0), recheck_s=1000)
    d.send(SID, "k", "faça")
    result = d.run("apply", SID, send_key="k", check=fail, timeout_active_s=1000, max_resumes=2, should_stop=lambda: True)
    assert result.outcome is Outcome.STOPPED and result.counters.resumes == 0
    assert len(api.sent) == 1


def test_without_stop_request_nothing_changes(tmp_path):
    api = FakeAPI([DONE])
    d = driver(api, tmp_path)
    d.send(SID, "k", "faça")
    result = d.follow("apply", SID, check=ok, timeout_active_s=10, expect_send_key="k", should_stop=lambda: False)
    assert result.outcome is Outcome.COMPLETED and api.aborted == []


def test_final_text_comes_from_history_when_events_lack_role(tmp_path):
    """Reconexão rápida: a parte de texto chega pelos eventos sem o message.updated (criado antes da assinatura)."""
    api = FakeAPI()
    api.add_user(message_id("k"))
    api.state = "busy"
    orphan = ev("message.part.updated", part={"id": "p1", "type": "text", "text": "pong", "messageID": "msg_x", "sessionID": SID})
    api.q.put(orphan)

    def finish_now(_sid, calls=[]):
        calls.append(1)
        if len(calls) == 1:
            return "busy"
        if not any(m["info"]["role"] == "assistant" for m in api.msgs):
            api.add_assistant("pong")
        return "idle"

    api.status = finish_now
    api.q.put(ev("session.idle"))
    result = driver(api, tmp_path).follow("propose", SID, check=ok, timeout_active_s=10, expect_send_key="k")
    assert result.outcome is Outcome.COMPLETED
    assert result.counters.last_message == "pong"
