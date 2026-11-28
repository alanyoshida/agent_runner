"""Testes do driver de sessão com uma API falsa (sem servidor nem LLM)."""

import builtins
import json
import queue
from pathlib import Path

import pytest

from orcspike.session import (
    AUTO_ANSWER,
    RESUME_TEXT,
    CheckResult,
    Outcome,
    SessionDriver,
    UnknownCommandError,
    auto_answerer,
    interactive_answerer,
)

FIXTURES = Path(__file__).parent / "fixtures"
SID = "ses_1"


def ev(etype, **props):
    props.setdefault("sessionID", SID)
    return {"id": f"evt_{etype}", "type": etype, "properties": props}


IDLE = ev("session.idle")


def question_event(custom=True):
    return ev(
        "question.asked",
        id="que_1",
        questions=[{
            "question": "Mensal ou anual?",
            "header": "Cobrança",
            "custom": custom,
            "options": [
                {"label": "Mensal", "description": "cobra todo mês"},
                {"label": "Anual", "description": "cobra uma vez por ano"},
            ],
        }],
    )


class FakeAPI:
    """Cada envio (comando, prompt, resposta) libera o próximo lote de eventos do roteiro."""

    def __init__(self, script, commands=("opsx-propose", "opsx-apply")):
        self.script = list(script)
        self._commands = list(commands)
        self.q = queue.Queue()
        self.sent = []
        self.replies = []
        self.aborted = []

    def _release(self):
        if self.script:
            for e in self.script.pop(0):
                self.q.put(e)

    def commands(self):
        return self._commands

    def create_session(self, title):
        return SID

    def send_command(self, session_id, command, arguments):
        self.sent.append(("command", command, arguments))
        self._release()

    def send_prompt(self, session_id, text):
        self.sent.append(("prompt", text))
        self._release()

    def reply_question(self, request_id, answers):
        self.replies.append((request_id, answers))
        self._release()

    def abort(self, session_id):
        self.aborted.append(session_id)

    def events(self):
        return self.q

    def close(self):
        pass


class FakeClock:
    def __init__(self, step=0.0):
        self.t = 0.0
        self.step = step

    def __call__(self):
        self.t += self.step
        return self.t


def driver(api, tmp_path, clock=None):
    return SessionDriver(api, tmp_path / "events.jsonl", clock=clock or FakeClock(), poll_s=0.01)


ok = lambda: CheckResult(True, "ok")  # noqa: E731
fail = lambda: CheckResult(False, "artefato ausente")  # noqa: E731


def test_unknown_command_fails_before_sending(tmp_path):
    api = FakeAPI([[IDLE]])
    d = driver(api, tmp_path)
    with pytest.raises(UnknownCommandError, match="nao-existe"):
        d.run_step("propose", SID, command="nao-existe", check=ok, timeout_active_s=10)
    assert api.sent == []


def test_events_are_recorded_in_order_from_real_recording(tmp_path):
    recorded = [json.loads(line) for line in (FIXTURES / "events-mock-prompt.jsonl").read_text().splitlines()]
    sid = next(e["properties"]["sessionID"] for e in recorded if e["type"] == "session.idle")
    api = FakeAPI([recorded])
    d = SessionDriver(api, tmp_path / "events.jsonl", poll_s=0.01)
    result = d.run_step("propose", sid, prompt="diga oi", check=ok, timeout_active_s=60)

    assert result.outcome is Outcome.COMPLETED
    assert result.last_message == "pong"
    assert result.tokens["input"] > 0
    lines = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    expected = [e["id"] for e in recorded if d._session_of(e) == sid]
    got = [line["event"]["id"] for line in lines]
    assert got == expected[: len(got)] and got[-1] == next(e["id"] for e in recorded if e["type"] == "session.idle")
    assert all(line["step"] == "propose" for line in lines)


def test_tool_calls_are_counted(tmp_path):
    tool = ev("message.part.updated", part={"id": "prt_t1", "type": "tool", "tool": "bash", "sessionID": SID})
    api = FakeAPI([[tool, tool, IDLE]])
    result = driver(api, tmp_path).run_step("apply", SID, command="opsx-apply", check=ok, timeout_active_s=10)
    assert result.tool_calls == 1
    recorded = (tmp_path / "events.jsonl").read_text()
    assert '"tool": "bash"' in recorded


def test_completed_requires_idle_and_check(tmp_path):
    api = FakeAPI([[IDLE]])
    result = driver(api, tmp_path).run_step("propose", SID, command="opsx-propose", arguments="x", check=ok, timeout_active_s=10)
    assert result.outcome is Outcome.COMPLETED
    assert api.sent == [("command", "opsx-propose", "x")]


def test_question_without_answerer_is_pending(tmp_path):
    api = FakeAPI([[question_event()]])
    result = driver(api, tmp_path).run_step("propose", SID, command="opsx-propose", check=ok, timeout_active_s=10)
    assert result.outcome is Outcome.QUESTION
    assert result.question.request_id == "que_1"
    assert result.question.questions[0]["options"][1]["label"] == "Anual"
    assert "Mensal ou anual?" in result.detail


def test_incomplete_when_idle_but_check_fails(tmp_path):
    text = ev("message.part.updated", part={"id": "p1", "type": "text", "text": "Qual banco devo usar?", "messageID": "m1", "sessionID": SID})
    role = ev("message.updated", info={"id": "m1", "role": "assistant", "sessionID": SID})
    api = FakeAPI([[role, text, IDLE]])
    result = driver(api, tmp_path).run_step("propose", SID, command="opsx-propose", check=fail, timeout_active_s=10)
    assert result.outcome is Outcome.INCOMPLETE
    assert result.last_message == "Qual banco devo usar?"
    assert result.detail == "artefato ausente"


def test_session_error_is_error(tmp_path):
    err = ev("session.error", error={"name": "APIError", "data": {"message": "Budget has been exceeded!"}})
    api = FakeAPI([[err]])
    result = driver(api, tmp_path).run_step("apply", SID, command="opsx-apply", check=ok, timeout_active_s=10)
    assert result.outcome is Outcome.ERROR
    assert "Budget has been exceeded" in result.detail


def test_permission_request_is_error_and_aborts(tmp_path):
    perm = ev("permission.asked", id="per_1", permission="bash", patterns=["rm -rf /"], metadata={}, always=[])
    api = FakeAPI([[perm]])
    result = driver(api, tmp_path).run_step("apply", SID, command="opsx-apply", check=ok, timeout_active_s=10)
    assert result.outcome is Outcome.ERROR
    assert "permissão" in result.detail
    assert api.aborted == [SID]


def test_active_timeout_aborts(tmp_path):
    api = FakeAPI([[]])  # o agente nunca fica ocioso
    clock = FakeClock(step=1.0)
    result = driver(api, tmp_path, clock).run_step("apply", SID, command="opsx-apply", check=ok, timeout_active_s=5)
    assert result.outcome is Outcome.TIMEOUT
    assert api.aborted == [SID]


def test_waiting_for_answer_does_not_count_as_active_time(tmp_path):
    clock = FakeClock(step=0.1)

    def slow_human(question):
        clock.t += 100_000  # a resposta demora muito mais que o limite
        return [["Mensal"]]

    api = FakeAPI([[question_event()], [IDLE]])
    result = driver(api, tmp_path, clock).run_step(
        "propose", SID, command="opsx-propose", check=ok, timeout_active_s=10, answerer=slow_human
    )
    assert result.outcome is Outcome.COMPLETED
    assert result.active_s < 10
    assert api.aborted == []


def test_interactive_answer_reaches_same_session(tmp_path):
    api = FakeAPI([[question_event()], [IDLE]])
    printed = []
    answerer = lambda q: interactive_answerer(q, input_fn=lambda prompt: "2", print_fn=printed.append)  # noqa: E731
    result = driver(api, tmp_path).run_step(
        "propose", SID, command="opsx-propose", check=ok, timeout_active_s=10, answerer=answerer
    )
    assert result.outcome is Outcome.COMPLETED
    assert api.replies == [("que_1", [["Anual"]])]
    assert any("Mensal ou anual?" in p for p in printed)
    assert result.questions[0]["answers"] == [["Anual"]]


def test_auto_answer_does_not_read_stdin(tmp_path, monkeypatch):
    monkeypatch.setattr(builtins, "input", lambda *a: pytest.fail("o modo automático leu a entrada padrão"))
    api = FakeAPI([[question_event()], [IDLE]])
    result = driver(api, tmp_path).run_step(
        "propose", SID, command="opsx-propose", check=ok, timeout_active_s=10, answerer=auto_answerer
    )
    assert result.outcome is Outcome.COMPLETED
    assert api.replies == [("que_1", [[AUTO_ANSWER]])]
    assert result.questions[0]["answers"] == [[AUTO_ANSWER]]


def test_auto_answer_picks_first_option_when_custom_text_not_allowed():
    from orcspike.session import Question

    q = Question("que_2", [{"question": "?", "custom": False, "options": [{"label": "A", "description": ""}]}])
    assert auto_answerer(q) == [["A"]]


def test_resume_resolves(tmp_path):
    calls = iter([CheckResult(False, "faltam tarefas"), CheckResult(True, "ok")])
    api = FakeAPI([[IDLE], [IDLE]])
    result = driver(api, tmp_path).run_step(
        "apply", SID, command="opsx-apply", check=lambda: next(calls), timeout_active_s=10, max_resumes=2
    )
    assert result.outcome is Outcome.COMPLETED
    assert result.resumes == 1
    assert api.sent[1] == ("prompt", RESUME_TEXT)


def test_resumes_exhausted(tmp_path):
    api = FakeAPI([[IDLE], [IDLE], [IDLE], [IDLE]])
    result = driver(api, tmp_path).run_step(
        "apply", SID, command="opsx-apply", check=fail, timeout_active_s=10, max_resumes=2
    )
    assert result.outcome is Outcome.INCOMPLETE
    assert result.resumes == 2
    assert [s for s in api.sent if s[0] == "prompt"] == [("prompt", RESUME_TEXT)] * 2


def test_real_recording_with_tool_calls(tmp_path):
    """Gravação real (tarefa 5.1): o modelo listou arquivos e rodou os testes."""
    recorded = [json.loads(line) for line in (FIXTURES / "events-sample.jsonl").read_text().splitlines()]
    sid = next(e["properties"]["sessionID"] for e in recorded if e["type"] == "session.idle")
    api = FakeAPI([recorded])
    d = SessionDriver(api, tmp_path / "events.jsonl", poll_s=0.01)
    result = d.run_step("sample", sid, prompt="x", check=ok, timeout_active_s=60)
    assert result.outcome is Outcome.COMPLETED
    assert result.tool_calls >= 1
    assert result.tokens["input"] > 0 and result.tokens["output"] > 0
    assert "5" in result.last_message
