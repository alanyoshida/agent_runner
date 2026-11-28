"""API falsa do OpenCode com estado (histórico, status e perguntas pendentes), para os testes do driver."""

from __future__ import annotations

import itertools
import queue

SID = "ses_1"
_ids = itertools.count(1)


def ev(etype, **props):
    props.setdefault("sessionID", SID)
    return {"id": f"evt_{etype}_{next(_ids)}", "type": etype, "properties": props}


def question_props(request_id="que_1", text="Mensal ou anual?"):
    return {
        "id": request_id,
        "questions": [{
            "question": text, "header": "Cobrança", "custom": True,
            "options": [{"label": "Mensal", "description": "todo mês"}, {"label": "Anual", "description": "uma vez"}],
        }],
    }


class FakeAPI:
    """Cada envio (prompt ou resposta) dispara o próximo item do roteiro.

    Um item do roteiro é uma lista de passos; cada passo é um evento (dict) ou uma ação sobre o estado:
    ("busy",), ("assistant", "texto"), ("question", props), ("clear_question",).
    """

    def __init__(self, script=(), commands=None):
        self.script = list(script)
        self.q: queue.Queue = queue.Queue()
        self.msgs: list[dict] = []
        self.state = "idle"
        self.questions: list[dict] = []
        self.sent: list[tuple] = []
        self.replies: list[tuple] = []
        self.aborted: list[str] = []
        self._commands = commands or [
            {"name": "opsx-propose", "template": "PROPOSE: $ARGUMENTS"},
            {"name": "opsx-apply", "template": "APPLY: $ARGUMENTS"},
        ]
        self._seq = 0

    # --- utilitários do teste -------------------------------------------------------------------
    def _next_id(self, prefix):
        self._seq += 1
        return f"{prefix}_ffff{self._seq:08d}"

    def add_user(self, mid):
        self.msgs.append({"info": {"id": mid, "role": "user", "time": {"created": 1}}, "parts": []})

    def add_assistant(self, text="ok", completed=True):
        mid = self._next_id("msg")
        info = {"id": mid, "role": "assistant", "time": {"created": 1, **({"completed": 2} if completed else {})}}
        self.msgs.append({"info": info, "parts": [{"type": "text", "text": text}]})

    def run_steps(self, steps):
        for s in steps:
            if isinstance(s, dict):
                self.q.put(s)
            elif s[0] == "busy":
                self.state = "busy"
            elif s[0] == "assistant":
                self.add_assistant(s[1])
                self.state = "idle"
            elif s[0] == "question":
                self.questions.append({"id": s[1]["id"], "sessionID": SID, "questions": s[1]["questions"]})
            elif s[0] == "clear_question":
                self.questions.clear()

    def _release(self):
        if self.script:
            self.run_steps(self.script.pop(0))

    # --- API ------------------------------------------------------------------------------------
    def commands(self):
        return self._commands

    def create_session(self, title):
        return SID

    def messages(self, session_id):
        return list(self.msgs)

    def status(self, session_id):
        return self.state

    def pending_questions(self, session_id):
        return list(self.questions)

    def send_prompt(self, session_id, text, *, message_id, model=None, tools=None):
        self.sent.append((text, message_id, model, tools))
        self.add_user(message_id)
        self.state = "busy"
        self._release()

    def reply_question(self, request_id, answers):
        self.replies.append((request_id, answers))
        self.questions = [q for q in self.questions if q["id"] != request_id]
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
