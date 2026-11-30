"""Driver de sessão da fábrica: conduz uma sessão do `opencode serve` pela API HTTP, de forma reentrante.

Partes do spike (orcspike.session): classificação por eventos, relógio de tempo ativo que para em pergunta
pendente e conferência injetada. Novo aqui, a partir das verificações em factory/NOTES.md:

- Envio só por `prompt_async` (os comandos do OpenSpec vão como template expandido, equivalente ao
  `/command`), com `messageID` gerado na hora: prefixo de tempo atual + sufixo derivado de uma chave de
  envio. Antes de enviar, o driver procura o sufixo no histórico: reexecutar não reenvia.
- `follow` reconecta: assina os eventos e só então consulta `GET /session/status`, `GET /question` e o
  histórico, sem depender de eventos emitidos enquanto estava desconectado.
- Contagens (tempo ativo, ferramentas, tokens, perguntas, retomadas) vivem num `StepCounters`
  serializável, passado de uma chamada para a outra: uma etapa suspensa por pergunta continua depois.
"""

from __future__ import annotations

import enum
import hashlib
import json
import queue
import secrets
import string
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx

RESUME_TEXT = (
    "Continue a tarefa do ponto em que parou até concluí-la. Se tiver uma dúvida de requisito que bloqueie, "
    "pergunte com a ferramenta de pergunta; dúvidas técnicas, decida e registre no design.md da change."
)
QUESTION_EVENTS = {"question.asked", "question.v2.asked"}
ANSWERED_EVENTS = {"question.replied", "question.rejected", "question.v2.replied", "question.v2.rejected"}
SKIPPED_EVENTS = {"message.part.delta", "server.heartbeat", "plugin.added", "catalog.updated"}
_B62 = string.digits + string.ascii_uppercase + string.ascii_lowercase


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
    STOPPED = "interrompida"


@dataclass
class CheckResult:
    ok: bool
    detail: str = ""


Check = Callable[[], CheckResult]
Progress = Callable[[dict[str, Any]], None]
ShouldStop = Callable[[], bool]
STOPPED_DETAIL = "interrompida pelo operador"


@dataclass
class Question:
    request_id: str
    questions: list[dict[str, Any]]

    def text(self) -> str:
        return "\n".join(q.get("question", "") for q in self.questions)


def _empty_tokens() -> dict[str, int]:
    return {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0}


@dataclass
class StepCounters:
    """Contagens acumuladas de uma etapa, que atravessam chamadas (e checkpoints do grafo)."""

    active_s: float = 0.0
    tool_calls: int = 0
    resumes: int = 0
    tokens: dict[str, int] = field(default_factory=_empty_tokens)
    questions: list[dict[str, Any]] = field(default_factory=list)
    last_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "StepCounters":
        if not data:
            return cls()
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class StepResult:
    outcome: Outcome
    detail: str
    counters: StepCounters
    question: Question | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "detail": self.detail,
            "question": asdict(self.question) if self.question else None,
            **self.counters.to_dict(),
        }


# --- IDs de mensagem ----------------------------------------------------------------------------
_id_lock = threading.Lock()
_last_ms = 0
_counter = 0


def send_suffix(send_key: str) -> str:
    """14 caracteres base62 derivados da chave de envio (`run_id:etapa:tentativa`)."""
    digest = hashlib.sha256(send_key.encode()).digest()
    return "".join(_B62[b % 62] for b in digest[:14])


def message_id(send_key: str, now_ms: int | None = None) -> str:
    """ID no formato crescente do OpenCode (`msg_` + 12 hex de tempo), com o sufixo da chave de envio."""
    global _last_ms, _counter
    with _id_lock:
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        if now != _last_ms:
            _last_ms, _counter = now, 0
        _counter += 1
        value = now * 0x1000 + _counter
    time_hex = "".join(f"{(value >> (40 - 8 * i)) & 0xFF:02x}" for i in range(6))
    return f"msg_{time_hex}{send_suffix(send_key)}"


# --- API ----------------------------------------------------------------------------------------
class OpenCodeAPI(Protocol):
    def commands(self) -> list[dict[str, Any]]: ...
    def create_session(self, title: str) -> str: ...
    def messages(self, session_id: str) -> list[dict[str, Any]]: ...
    def status(self, session_id: str) -> str: ...
    def pending_questions(self, session_id: str) -> list[dict[str, Any]]: ...
    def send_prompt(self, session_id: str, text: str, *, message_id: str, model: dict | None = None,
                    tools: dict[str, bool] | None = None) -> None: ...
    def reply_question(self, request_id: str, answers: list[list[str]]) -> None: ...
    def abort(self, session_id: str) -> None: ...
    def events(self) -> "queue.Queue[dict]": ...
    def close(self) -> None: ...


class HttpOpenCodeAPI:
    """Implementação real sobre HTTP + SSE. O construtor só volta depois de assinar `/event`."""

    def __init__(self, base_url: str, auth: tuple[str, str] | None = None, *, connect_timeout_s: float = 15) -> None:
        self._base_url = base_url
        self._auth = auth
        self._client = httpx.Client(base_url=base_url, auth=auth, timeout=60)
        self._queue: queue.Queue[dict] = queue.Queue()
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._listener = threading.Thread(target=self._listen, name="opencode-sse", daemon=True)
        self._listener.start()
        if not self._connected.wait(connect_timeout_s):
            self.close()
            raise DriverError("não consegui assinar o fluxo de eventos /event")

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

    def _check(self, resp: httpx.Response, what: str) -> httpx.Response:
        if resp.status_code >= 400:
            raise DriverError(f"{what} -> HTTP {resp.status_code}: {resp.text[:300]}")
        return resp

    def events(self) -> "queue.Queue[dict]":
        return self._queue

    def commands(self) -> list[dict[str, Any]]:
        return self._check(self._client.get("/command"), "GET /command").json()

    def create_session(self, title: str) -> str:
        return self._check(self._client.post("/session", json={"title": title}), "POST /session").json()["id"]

    def messages(self, session_id: str) -> list[dict[str, Any]]:
        return self._check(self._client.get(f"/session/{session_id}/message"), "GET /message").json()

    def status(self, session_id: str) -> str:
        data = self._check(self._client.get("/session/status"), "GET /session/status").json()
        return (data.get(session_id) or {"type": "idle"}).get("type", "idle")

    def pending_questions(self, session_id: str) -> list[dict[str, Any]]:
        data = self._check(self._client.get("/question"), "GET /question").json()
        return [q for q in data if q.get("sessionID") == session_id]

    def send_prompt(self, session_id: str, text: str, *, message_id: str, model: dict | None = None,
                    tools: dict[str, bool] | None = None, agent: str | None = None) -> None:
        body: dict[str, Any] = {"messageID": message_id, "parts": [{"type": "text", "text": text}]}
        if model:
            body["model"] = model
        if agent:
            body["agent"] = agent  # agente do opencode.json do Run (fluxos declarados, design D6)
        if tools is not None:
            body["tools"] = tools
        self._check(self._client.post(f"/session/{session_id}/prompt_async", json=body), "prompt_async")

    def reply_question(self, request_id: str, answers: list[list[str]]) -> None:
        self._check(self._client.post(f"/question/{request_id}/reply", json={"answers": answers}), "question reply")

    def abort(self, session_id: str) -> None:
        try:
            self._client.post(f"/session/{session_id}/abort")
        except httpx.HTTPError:
            pass

    def close(self) -> None:
        self._stop.set()
        self._client.close()


# --- driver -------------------------------------------------------------------------------------
class SessionDriver:
    def __init__(
        self,
        api: OpenCodeAPI,
        events_path: Path,
        *,
        clock: Callable[[], float] = time.monotonic,
        poll_s: float = 0.5,
        recheck_s: float = 15.0,
        progress: Progress | None = None,
    ) -> None:
        self.api = api
        self.events_path = events_path
        self.clock = clock
        self.poll_s = poll_s
        self.recheck_s = recheck_s
        self.progress = progress or (lambda _: None)
        events_path.parent.mkdir(parents=True, exist_ok=True)

    # --- envio ----------------------------------------------------------------------------------
    def create_session(self, title: str) -> str:
        return self.api.create_session(title)

    def expand_command(self, command: str, arguments: str = "") -> str:
        """Texto equivalente a `/command <command> <arguments>` (verificado em NOTES.md, 1.2)."""
        for c in self.api.commands():
            if c.get("name") == command:
                return c["template"].replace("$ARGUMENTS", arguments)
        names = ", ".join(c.get("name", "") for c in self.api.commands())
        raise UnknownCommandError(f"comando inexistente no servidor: {command!r} (disponíveis: {names})")

    def already_sent(self, session_id: str, send_key: str) -> bool:
        suffix = send_suffix(send_key)
        return any(m["info"]["id"].endswith(suffix) for m in self.api.messages(session_id) if m["info"].get("role") == "user")

    def send(self, session_id: str, send_key: str, text: str, *, model: dict | None = None,
             tools: dict[str, bool] | None = None, agent: str | None = None) -> bool:
        """Envia uma mensagem uma única vez por chave de envio. Devolve False se ela já tinha sido enviada."""
        if self.already_sent(session_id, send_key):
            return False
        if agent:
            self.api.send_prompt(session_id, text, message_id=message_id(send_key), model=model, tools=tools, agent=agent)
        else:
            self.api.send_prompt(session_id, text, message_id=message_id(send_key), model=model, tools=tools)
        return True

    def answer(self, session_id: str, request_id: str, answers: list[list[str]]) -> bool:
        """Entrega a resposta só se a pergunta ainda está pendente na sessão. Devolve False se não estava."""
        if not any(q.get("id") == request_id for q in self.api.pending_questions(session_id)):
            return False
        self.api.reply_question(request_id, answers)
        return True

    # --- registro -------------------------------------------------------------------------------
    def _record(self, step: str, event: dict) -> None:
        if event.get("type") in SKIPPED_EVENTS:
            return
        with self.events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": time.time(), "step": step, "event": event}, ensure_ascii=False) + "\n")

    @staticmethod
    def session_of(event: dict) -> str | None:
        props = event.get("properties") or {}
        return props.get("sessionID") or (props.get("info") or {}).get("sessionID") or (props.get("part") or {}).get("sessionID")

    # --- estado atual pela API ------------------------------------------------------------------
    def _settled(self, session_id: str, expect_suffix: str | None) -> tuple[bool, str]:
        """A sessão terminou de responder? (ociosa e a última mensagem é do assistente, concluída).

        Com `expect_suffix`, a mensagem enviada com aquele sufixo tem que já estar no histórico.
        Devolve também o texto da última resposta.
        """
        if self.api.status(session_id) != "idle":
            return False, ""
        msgs = self.api.messages(session_id)
        if expect_suffix and not any(m["info"]["id"].endswith(expect_suffix) for m in msgs):
            return False, ""
        if not msgs:
            return False, ""
        last = msgs[-1]
        info = last["info"]
        if info.get("role") != "assistant" or not (info.get("time") or {}).get("completed"):
            return False, ""
        users = [m["info"]["id"] for m in msgs if m["info"].get("role") == "user"]
        if users and info["id"] < max(users):
            return False, ""
        text = "\n".join(p.get("text", "") for p in last.get("parts", []) if p.get("type") == "text").strip()
        return True, text

    def _last_assistant_text(self, session_id: str) -> str:
        """Texto da última mensagem do assistente que tem texto ("" se não houver ou a consulta falhar)."""
        try:
            msgs = self.api.messages(session_id)
        except Exception:
            return ""
        for m in reversed(msgs):
            if m["info"].get("role") != "assistant":
                continue
            text = "\n".join(p.get("text", "") for p in m.get("parts", []) if p.get("type") == "text").strip()
            if text:
                return text
        return ""

    def _pending(self, session_id: str) -> Question | None:
        pending = self.api.pending_questions(session_id)
        if not pending:
            return None
        q = pending[0]
        return Question(request_id=q["id"], questions=q.get("questions") or [])

    # --- acompanhamento -------------------------------------------------------------------------
    def follow(
        self,
        step: str,
        session_id: str,
        *,
        check: Check,
        timeout_active_s: float,
        counters: StepCounters | None = None,
        expect_send_key: str | None = None,
        should_stop: ShouldStop | None = None,
    ) -> StepResult:
        """Acompanha a sessão até um resultado, sem enviar nada. Serve tanto para o primeiro
        acompanhamento depois de um envio quanto para reconectar depois de um reinício.

        `should_stop` é consultada a cada volta do laço de espera (no máximo `poll_s` entre consultas).
        Quando devolve True, a sessão é abortada e o resultado é "interrompida", com as contagens até ali."""
        c = counters or StepCounters()
        expect_suffix = send_suffix(expect_send_key) if expect_send_key else None
        q = self.api.events()  # já assinado: eventos daqui em diante não se perdem

        def question_result(question: Question) -> StepResult:
            if not any(x.get("request_id") == question.request_id for x in c.questions):
                c.questions.append({"request_id": question.request_id, "questions": question.questions})
            return StepResult(Outcome.QUESTION, question.text(), c, question)

        def finish() -> StepResult:
            # O texto final vem do histórico, que é a fonte da verdade: pelos eventos, uma parte de texto
            # chega sem o papel da mensagem quando ela foi criada antes da assinatura (reconexão rápida).
            text = self._last_assistant_text(session_id)
            if text:
                c.last_message = text
            result = check()
            return StepResult(Outcome.COMPLETED if result.ok else Outcome.INCOMPLETE, result.detail, c)

        seen_tools: set[str] = set()
        seen_steps: set[str] = set()
        roles: dict[str, str] = {}

        def absorb(event: dict) -> StepResult | str | None:
            """Contabiliza o evento. Devolve um resultado final, "idle", "question" ou None."""
            self._record(step, event)
            etype = event.get("type")
            props = event.get("properties") or {}
            if etype == "message.updated":
                info = props.get("info") or {}
                if info.get("id"):
                    roles[info["id"]] = info.get("role", "")
            elif etype == "message.part.updated":
                part = props.get("part") or {}
                ptype = part.get("type")
                if ptype == "text" and roles.get(part.get("messageID")) == "assistant" and part.get("text"):
                    c.last_message = part["text"]
                    self.progress({"etapa": step, "tipo": "texto", "texto": part["text"][:500]})
                elif ptype == "tool" and part.get("id") not in seen_tools:
                    seen_tools.add(part.get("id"))
                    c.tool_calls += 1
                    self.progress({"etapa": step, "tipo": "ferramenta", "ferramenta": part.get("tool")})
                elif ptype == "step-finish" and part.get("id") not in seen_steps:
                    seen_steps.add(part.get("id"))
                    tok = part.get("tokens") or {}
                    cache = tok.get("cache") or {}
                    for k, v in (("input", tok.get("input")), ("output", tok.get("output")),
                                 ("reasoning", tok.get("reasoning")), ("cache_read", cache.get("read")),
                                 ("cache_write", cache.get("write"))):
                        c.tokens[k] = c.tokens.get(k, 0) + int(v or 0)
                    self.progress({"etapa": step, "tipo": "tokens", "tokens": dict(c.tokens)})
            elif etype in QUESTION_EVENTS:
                question = Question(request_id=props.get("id", ""), questions=props.get("questions") or [])
                return question_result(question)
            elif etype == "permission.asked":
                self.api.abort(session_id)
                return StepResult(Outcome.ERROR, f"pedido de permissão emitido ({props.get('permission')}: "
                                  f"{props.get('patterns')}); o sandbox deveria liberar tudo", c)
            elif etype == "session.error":
                err = props.get("error") or {}
                name = err.get("name", "erro")
                if name != "MessageAbortedError":
                    message = (err.get("data") or {}).get("message", "")
                    return StepResult(Outcome.ERROR, f"{name}: {message}".strip(), c)
            elif etype == "session.idle":
                return "idle"
            return None

        def state_by_api() -> StepResult | None:
            pending = self._pending(session_id)
            if pending:
                return question_result(pending)
            settled, text = self._settled(session_id, expect_suffix)
            if settled:
                c.last_message = text or c.last_message
                return finish()
            return None

        # 1) o que já está na fila (eventos de uma etapa que pode ter terminado antes desta chamada);
        #    perguntas e "idle" daqui são decididos pela API logo abaixo, que é a fonte da verdade.
        saw_idle = False
        while True:
            try:
                event = q.get_nowait()
            except queue.Empty:
                break
            if self.session_of(event) != session_id:
                continue
            outcome = absorb(event)
            saw_idle = saw_idle or outcome == "idle"
            if isinstance(outcome, StepResult) and outcome.outcome is not Outcome.QUESTION:
                return outcome
        # 2) estado atual pela API.
        result = state_by_api()
        if result:
            return result
        # 3) eventos daqui em diante.
        last_tick = self.clock()
        last_event = last_tick
        while True:
            now = self.clock()
            c.active_s += now - last_tick
            last_tick = now
            if c.active_s > timeout_active_s:
                self.api.abort(session_id)
                return StepResult(Outcome.TIMEOUT, f"limite de {timeout_active_s:.0f}s de execução ativa", c)
            if should_stop is not None and should_stop():
                self.api.abort(session_id)
                return StepResult(Outcome.STOPPED, STOPPED_DETAIL, c)
            try:
                event = q.get(timeout=self.poll_s)
            except queue.Empty:
                if saw_idle or now - last_event >= self.recheck_s:
                    saw_idle = False
                    # Sem eventos há um tempo: confere pela API (o SSE pode ter caído).
                    last_event = now
                    result = state_by_api()
                    if result:
                        return result
                continue
            if self.session_of(event) != session_id:
                continue
            last_event = self.clock()
            outcome = absorb(event)
            if isinstance(outcome, StepResult):
                return outcome
            if outcome == "idle":
                if expect_suffix and not self._settled(session_id, expect_suffix)[0]:
                    continue  # ociosa antes de a nossa mensagem começar
                return finish()

    def run(
        self,
        step: str,
        session_id: str,
        *,
        send_key: str,
        check: Check,
        timeout_active_s: float,
        counters: StepCounters | None = None,
        max_resumes: int = 0,
        resume_text: str = RESUME_TEXT,
        model: dict | None = None,
        should_stop: ShouldStop | None = None,
    ) -> StepResult:
        """Acompanha até um resultado e, se a etapa ficar incompleta, manda continuar na mesma sessão
        (até `max_resumes` vezes). Cada retomada tem chave de envio própria: reexecutar não duplica."""
        c = counters or StepCounters()
        expect = send_key if c.resumes == 0 else f"{send_key}:retomada{c.resumes}"
        while True:
            result = self.follow(step, session_id, check=check, timeout_active_s=timeout_active_s,
                                 counters=c, expect_send_key=expect, should_stop=should_stop)
            if result.outcome is Outcome.INCOMPLETE and c.resumes < max_resumes:
                c.resumes += 1
                expect = f"{send_key}:retomada{c.resumes}"
                self.send(session_id, expect, resume_text, model=model)
                continue
            return result
