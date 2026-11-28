"""Driver de sessão: conduz uma sessão do `opencode serve` pela API HTTP.

Fatos da API do OpenCode 1.19.5 usados aqui (gravados em tests/fixtures/):
- `GET /command` lista os comandos (os do OpenSpec aparecem como `opsx-propose`, `opsx-apply`...).
- `POST /session/{id}/command` é síncrono: só responde quando o agente termina. Por isso roda numa thread
  e o fim da etapa é decidido pelos eventos de `GET /event` (SSE).
- `POST /session/{id}/prompt_async` envia texto e responde 204 na hora.
- Eventos: `session.idle`, `session.error`, `question.asked` (e `question.v2.asked`), `permission.asked`,
  `message.updated`, `message.part.updated` (partes `text`, `tool`, `step-finish` com tokens).
- Responder pergunta: `POST /question/{id}/reply` com `{"answers": [[...], ...]}`.

O driver não sabe nada de OpenSpec: a conferência de cada etapa é uma função recebida de quem chama.
"""

from __future__ import annotations

import enum
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx

# Instrução fixa do modo automático e das retomadas: o agente decide e registra a suposição.
AUTO_ANSWER = (
    "Não há uma pessoa disponível para responder. Decida você a opção mais razoável para o objetivo, "
    "registre a decisão e o motivo como suposição no design.md da change, e continue sem perguntar de novo."
)
RESUME_TEXT = (
    "Continue a tarefa até o fim. Não pare para perguntar: se houver dúvida, decida, registre a suposição "
    "no design.md da change e siga."
)

QUESTION_EVENTS = {"question.asked", "question.v2.asked"}
ANSWERED_EVENTS = {"question.replied", "question.rejected", "question.v2.replied", "question.v2.rejected"}
# Eventos que não ajudam a reconstruir a etapa e só incham o registro.
SKIPPED_EVENTS = {"message.part.delta", "server.heartbeat", "plugin.added", "catalog.updated"}


class DriverError(RuntimeError):
    pass


class UnknownCommandError(DriverError):
    pass


class Outcome(str, enum.Enum):
    COMPLETED = "concluida"
    QUESTION = "pergunta_pendente"
    INCOMPLETE = "incompleta"
    ERROR = "erro"
    TIMEOUT = "tempo_esgotado"


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    detail: str = ""


Check = Callable[[], CheckResult]


@dataclass
class Question:
    request_id: str
    questions: list[dict[str, Any]]

    def text(self) -> str:
        return " | ".join(q.get("question", "") for q in self.questions)


Answerer = Callable[[Question], list[list[str]]]


@dataclass
class StepResult:
    outcome: Outcome
    detail: str = ""
    question: Question | None = None
    last_message: str = ""
    active_s: float = 0.0
    wall_s: float = 0.0
    resumes: int = 0
    questions: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: int = 0
    tokens: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "detail": self.detail,
            "pending_question": self.question.questions if self.question else None,
            "last_message": self.last_message,
            "active_s": round(self.active_s, 1),
            "wall_s": round(self.wall_s, 1),
            "resumes": self.resumes,
            "questions": self.questions,
            "tool_calls": self.tool_calls,
            "tokens": self.tokens,
        }


class OpenCodeAPI(Protocol):
    def commands(self) -> list[str]: ...
    def create_session(self, title: str) -> str: ...
    def send_command(self, session_id: str, command: str, arguments: str) -> None: ...
    def send_prompt(self, session_id: str, text: str) -> None: ...
    def reply_question(self, request_id: str, answers: list[list[str]]) -> None: ...
    def abort(self, session_id: str) -> None: ...
    def events(self) -> "queue.Queue[dict]": ...
    def close(self) -> None: ...


class HttpOpenCodeAPI:
    """Implementação real sobre HTTP + SSE."""

    def __init__(self, base_url: str, auth: tuple[str, str] | None = None) -> None:
        self._base_url = base_url
        self._auth = auth
        self._client = httpx.Client(base_url=base_url, auth=auth, timeout=60)
        self._queue: queue.Queue[dict] = queue.Queue()
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._listener = threading.Thread(target=self._listen, name="opencode-sse", daemon=True)
        self._listener.start()
        if not self._connected.wait(15):
            raise DriverError("não consegui assinar o fluxo de eventos /event")
        # Erros de comandos síncronos que rodam em thread.
        self._command_errors: queue.Queue[str] = queue.Queue()

    def _listen(self) -> None:
        while not self._stop.is_set():
            try:
                with httpx.Client(base_url=self._base_url, auth=self._auth, timeout=None) as c:
                    with c.stream("GET", "/event") as resp:
                        resp.raise_for_status()
                        for line in resp.iter_lines():
                            if self._stop.is_set():
                                return
                            if not line.startswith("data:"):
                                continue
                            try:
                                event = json.loads(line[5:].strip())
                            except json.JSONDecodeError:
                                continue
                            if event.get("type") == "server.connected":
                                self._connected.set()
                            self._queue.put(event)
            except httpx.HTTPError:
                if self._stop.is_set():
                    return
                time.sleep(0.5)

    def events(self) -> "queue.Queue[dict]":
        return self._queue

    def commands(self) -> list[str]:
        resp = self._client.get("/command")
        resp.raise_for_status()
        return [c["name"] for c in resp.json()]

    def create_session(self, title: str) -> str:
        resp = self._client.post("/session", json={"title": title})
        resp.raise_for_status()
        return resp.json()["id"]

    def send_command(self, session_id: str, command: str, arguments: str) -> None:
        def run() -> None:
            try:
                with httpx.Client(base_url=self._base_url, auth=self._auth, timeout=None) as c:
                    resp = c.post(f"/session/{session_id}/command", json={"command": command, "arguments": arguments})
                    if resp.status_code >= 400:
                        self._command_errors.put(f"HTTP {resp.status_code}: {resp.text[:300]}")
            except httpx.HTTPError as exc:
                if not self._stop.is_set():
                    self._command_errors.put(f"{type(exc).__name__}: {exc}")

        threading.Thread(target=run, name=f"cmd-{command}", daemon=True).start()

    def send_prompt(self, session_id: str, text: str) -> None:
        resp = self._client.post(f"/session/{session_id}/prompt_async", json={"parts": [{"type": "text", "text": text}]})
        if resp.status_code >= 400:
            raise DriverError(f"prompt_async -> HTTP {resp.status_code}: {resp.text[:300]}")

    def reply_question(self, request_id: str, answers: list[list[str]]) -> None:
        resp = self._client.post(f"/question/{request_id}/reply", json={"answers": answers})
        if resp.status_code >= 400:
            raise DriverError(f"question reply -> HTTP {resp.status_code}: {resp.text[:300]}")

    def abort(self, session_id: str) -> None:
        try:
            self._client.post(f"/session/{session_id}/abort")
        except httpx.HTTPError:
            pass

    def close(self) -> None:
        self._stop.set()
        self._client.close()


@dataclass
class _StepState:
    session_id: str
    active_s: float = 0.0
    pending: Question | None = None
    questions: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: int = 0
    tokens: dict[str, int] = field(default_factory=lambda: {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0})
    roles: dict[str, str] = field(default_factory=dict)
    last_message: str = ""
    seen_tool_parts: set[str] = field(default_factory=set)
    seen_step_parts: set[str] = field(default_factory=set)


class SessionDriver:
    def __init__(
        self,
        api: OpenCodeAPI,
        events_path: Path,
        *,
        clock: Callable[[], float] = time.monotonic,
        poll_s: float = 0.5,
    ) -> None:
        self.api = api
        self.events_path = events_path
        self.clock = clock
        self.poll_s = poll_s
        events_path.parent.mkdir(parents=True, exist_ok=True)

    # --- envio --------------------------------------------------------------------------------
    def create_session(self, title: str) -> str:
        return self.api.create_session(title)

    def send_command(self, session_id: str, command: str, arguments: str = "") -> None:
        available = self.api.commands()
        if command not in available:
            raise UnknownCommandError(f"comando inexistente no servidor: {command!r} (disponíveis: {', '.join(available)})")
        self.api.send_command(session_id, command, arguments)

    # --- registro -----------------------------------------------------------------------------
    def _record(self, step: str, event: dict) -> None:
        if event.get("type") in SKIPPED_EVENTS:
            return
        with self.events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": time.time(), "step": step, "event": event}, ensure_ascii=False) + "\n")

    @staticmethod
    def _session_of(event: dict) -> str | None:
        props = event.get("properties") or {}
        return props.get("sessionID") or (props.get("info") or {}).get("sessionID") or (props.get("part") or {}).get("sessionID")

    def _drain_unrelated(self, session_id: str, step: str) -> None:
        q = self.api.events()
        while True:
            try:
                event = q.get_nowait()
            except queue.Empty:
                return
            if self._session_of(event) == session_id:
                self._record(step, event)

    def _absorb(self, state: _StepState, event: dict) -> None:
        etype = event.get("type")
        props = event.get("properties") or {}
        if etype == "message.updated":
            info = props.get("info") or {}
            if info.get("id"):
                state.roles[info["id"]] = info.get("role", "")
        elif etype == "message.part.updated":
            part = props.get("part") or {}
            ptype = part.get("type")
            if ptype == "text" and state.roles.get(part.get("messageID")) == "assistant" and part.get("text"):
                state.last_message = part["text"]
            elif ptype == "tool" and part.get("id") not in state.seen_tool_parts:
                state.seen_tool_parts.add(part.get("id"))
                state.tool_calls += 1
            elif ptype == "step-finish" and part.get("id") not in state.seen_step_parts:
                state.seen_step_parts.add(part.get("id"))
                tok = part.get("tokens") or {}
                cache = tok.get("cache") or {}
                state.tokens["input"] += int(tok.get("input") or 0)
                state.tokens["output"] += int(tok.get("output") or 0)
                state.tokens["reasoning"] += int(tok.get("reasoning") or 0)
                state.tokens["cache_read"] += int(cache.get("read") or 0)
                state.tokens["cache_write"] += int(cache.get("write") or 0)

    # --- espera e classificação ---------------------------------------------------------------
    def wait(self, state: _StepState, step: str, check: Check, timeout_active_s: float) -> StepResult:
        """Espera o fim da etapa e classifica o resultado.

        O relógio de execução ativa para enquanto há pergunta pendente.
        """
        q = self.api.events()
        last_tick = self.clock()
        while True:
            now = self.clock()
            if state.pending is None:
                state.active_s += now - last_tick
            last_tick = now

            command_error = self._command_error()
            if command_error:
                return self._result(state, Outcome.ERROR, f"o envio do comando falhou: {command_error}")

            if state.pending is None and state.active_s > timeout_active_s:
                self.api.abort(state.session_id)
                return self._result(state, Outcome.TIMEOUT, f"limite de {timeout_active_s:.0f}s de execução ativa")

            try:
                event = q.get(timeout=self.poll_s)
            except queue.Empty:
                continue
            if self._session_of(event) != state.session_id:
                continue
            self._record(step, event)
            self._absorb(state, event)
            etype = event.get("type")
            props = event.get("properties") or {}

            if etype in QUESTION_EVENTS:
                state.pending = Question(request_id=props.get("id", ""), questions=props.get("questions") or [])
                state.questions.append({"request_id": state.pending.request_id, "questions": state.pending.questions})
                return self._result(state, Outcome.QUESTION, state.pending.text(), question=state.pending)
            if etype in ANSWERED_EVENTS:
                state.pending = None
                continue
            if etype == "permission.asked":
                self.api.abort(state.session_id)
                return self._result(
                    state, Outcome.ERROR,
                    f"pedido de permissão emitido ({props.get('permission')}: {props.get('patterns')}); "
                    "o sandbox deveria liberar tudo",
                )
            if etype == "session.error":
                err = props.get("error") or {}
                name = err.get("name", "erro")
                message = (err.get("data") or {}).get("message", "")
                if name == "MessageAbortedError":
                    continue
                return self._result(state, Outcome.ERROR, f"{name}: {message}".strip())
            if etype == "session.idle":
                result = check()
                if result.ok:
                    return self._result(state, Outcome.COMPLETED, result.detail)
                return self._result(state, Outcome.INCOMPLETE, result.detail)

    def _command_error(self) -> str | None:
        errors = getattr(self.api, "_command_errors", None)
        if errors is None:
            return None
        try:
            return errors.get_nowait()
        except queue.Empty:
            return None

    @staticmethod
    def _result(state: _StepState, outcome: Outcome, detail: str, question: Question | None = None) -> StepResult:
        return StepResult(
            outcome=outcome,
            detail=detail,
            question=question,
            last_message=state.last_message,
            active_s=state.active_s,
            questions=list(state.questions),
            tool_calls=state.tool_calls,
            tokens=dict(state.tokens),
        )

    # --- etapa completa -----------------------------------------------------------------------
    def run_step(
        self,
        step: str,
        session_id: str,
        *,
        check: Check,
        timeout_active_s: float,
        command: str | None = None,
        arguments: str = "",
        prompt: str | None = None,
        answerer: Answerer | None = None,
        max_resumes: int = 0,
        resume_text: str = RESUME_TEXT,
    ) -> StepResult:
        """Envia o comando (ou prompt) e conduz a etapa até um resultado final.

        - Pergunta pendente: com `answerer`, a resposta vai para a mesma sessão e a etapa continua;
          sem `answerer`, a etapa termina como "pergunta pendente".
        - Incompleta: recebe `resume_text` na mesma sessão, até `max_resumes` vezes.
        """
        if (command is None) == (prompt is None):
            raise ValueError("informe command ou prompt, não os dois")
        started = self.clock()
        self._drain_unrelated(session_id, step)
        while self._command_error():  # erro atrasado de um comando anterior (ex.: abortado)
            pass
        if command is not None:
            self.send_command(session_id, command, arguments)
        else:
            self.api.send_prompt(session_id, prompt or "")

        state = _StepState(session_id=session_id)
        resumes = 0
        while True:
            result = self.wait(state, step, check, timeout_active_s)
            if result.outcome is Outcome.QUESTION and answerer is not None and result.question is not None:
                answers = answerer(result.question)
                state.questions[-1]["answers"] = answers
                self.api.reply_question(result.question.request_id, answers)
                state.pending = None
                continue
            if result.outcome is Outcome.INCOMPLETE and resumes < max_resumes:
                resumes += 1
                self.api.send_prompt(session_id, resume_text)
                continue
            result.resumes = resumes
            result.wall_s = self.clock() - started
            return result


# --- respondedores ----------------------------------------------------------------------------
def auto_answerer(question: Question) -> list[list[str]]:
    """Modo automático: instrução fixa para o agente decidir e registrar a suposição."""
    answers: list[list[str]] = []
    for q in question.questions:
        if q.get("custom", True) is not False:
            answers.append([AUTO_ANSWER])
        else:
            options = q.get("options") or []
            answers.append([options[0]["label"]] if options else [AUTO_ANSWER])
    return answers


def interactive_answerer(
    question: Question,
    *,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[..., None] = print,
) -> list[list[str]]:
    """Modo interativo: mostra a pergunta no terminal e devolve a resposta da pessoa."""
    answers: list[list[str]] = []
    for q in question.questions:
        print_fn(f"\n[agente pergunta] {q.get('question', '')}")
        options = q.get("options") or []
        for i, opt in enumerate(options, start=1):
            print_fn(f"  {i}. {opt.get('label')} - {opt.get('description', '')}")
        raw = input_fn("Resposta (número da opção ou texto livre): ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            answers.append([options[int(raw) - 1]["label"]])
        else:
            answers.append([raw])
    return answers
