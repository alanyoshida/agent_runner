"""Acesso às tabelas próprias do servidor: threads, execuções, interrupções, eventos e sessões (design D5).

Regras que este módulo garante dentro do banco, e não só em memória:
- uma thread tem no máximo uma execução ativa (índice único parcial e trava da linha da thread);
- uma interrupção só é respondida uma vez (`UPDATE ... WHERE status = 'pending'`);
- os eventos de uma thread têm sequência crescente e sem lacuna, mesmo com escritas concorrentes
  (o contador fica na linha da thread, e a trava da linha ordena os escritores).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterator

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

THREAD_STATUSES = ("idle", "busy", "interrupted", "error")
CHANNELS = ("lifecycle", "tasks", "custom", "input")
# Trava de transação que serializa os inícios de frente, para a contagem do limite ser exata.
_START_LOCK_KEY = 0x6F72635F73746172


@dataclass(frozen=True)
class Identity:
    """Quem faz a requisição: identificador estável do provedor, nome de usuário e papéis reconhecidos."""

    sub: str
    username: str
    roles: tuple[str, ...] = field(default_factory=tuple)

    def as_operator(self) -> dict[str, str]:
        """Forma entregue aos nós em `configurable.operador`."""
        return {"usuario": self.username, "sub": self.sub}


class StoreError(RuntimeError):
    """Operação recusada. `code` é um código de erro do Agent Protocol."""

    code = "invalid_argument"

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class NotFound(StoreError):
    code = "not_found"


class Conflict(StoreError):
    code = "invalid_argument"


class LimitReached(Conflict):
    def __init__(self, active: int, limit: int) -> None:
        super().__init__(f"{active} de {limit} frentes ativas")
        self.active, self.limit = active, limit


def channel_of(method: str) -> str:
    return "input" if method.startswith("input.") else method


def _session_hash(session_id: str) -> str:
    return hashlib.sha256(session_id.encode()).hexdigest()


class Store:
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    def _one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        with self.pool.connection() as conn:
            return conn.execute(sql, params).fetchone()  # type: ignore[arg-type]

    def _all(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self.pool.connection() as conn:
            return conn.execute(sql, params).fetchall()  # type: ignore[arg-type]

    # --- threads --------------------------------------------------------------------------------
    def create_thread(self, who: Identity, *, agent_id: str = "", metadata: dict[str, Any] | None = None,
                      thread_id: str | None = None) -> dict[str, Any]:
        thread_id = thread_id or str(uuid.uuid4())
        row = self._one(
            "INSERT INTO threads (thread_id, agent_id, metadata, created_by_sub, created_by) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (thread_id) DO NOTHING RETURNING *",
            (thread_id, agent_id, Jsonb(metadata or {}), who.sub, who.username))
        if row is None:
            raise Conflict(f"a thread {thread_id} já existe")
        return row

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        row = self._one("SELECT * FROM threads WHERE thread_id = %s", (thread_id,))
        if row is None:
            raise NotFound(f"thread inexistente: {thread_id}")
        return row

    def search_threads(self, *, status: str | None = None, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        if status is not None and status not in THREAD_STATUSES:
            raise StoreError(f"situação desconhecida: {status!r} (use uma de: {', '.join(THREAD_STATUSES)})")
        where, params = ("WHERE status = %s", (status,)) if status else ("", ())
        return self._all(f"SELECT * FROM threads {where} ORDER BY created_at DESC, thread_id LIMIT %s OFFSET %s",
                         (*params, limit, offset))

    def count_active_fronts(self) -> int:
        """Frentes sem estado final: já iniciadas e não encerradas. É o que consome sandbox."""
        return int(self._one("SELECT count(*) AS n FROM threads WHERE started AND final_state IS NULL")["n"])

    def update_summary(self, thread_id: str, summary: dict[str, Any]) -> None:
        self._one("UPDATE threads SET summary = summary || %s, updated_at = now() WHERE thread_id = %s RETURNING 1",
                  (Jsonb(summary), thread_id))

    # --- execuções ------------------------------------------------------------------------------
    def start_run(self, thread_id: str, who: Identity, *, kind: str, payload: dict[str, Any],
                  max_active: int | None = None, agent_id: str | None = None) -> dict[str, Any]:
        """Inicia a execução de uma thread sem execução ativa.

        `start` exige uma thread ainda não iniciada e respeita o limite de frentes ativas.
        `retry` continua do último checkpoint uma thread que terminou a execução anterior em erro.
        """
        with self.pool.connection() as conn, conn.transaction():
            if kind == "start":
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (_START_LOCK_KEY,))
            thread = conn.execute("SELECT * FROM threads WHERE thread_id = %s FOR UPDATE", (thread_id,)).fetchone()
            if thread is None:
                raise NotFound(f"thread inexistente: {thread_id}")
            status = thread["status"]
            if status == "busy":
                raise Conflict("a thread já tem uma execução em andamento")
            if status == "interrupted":
                raise Conflict("a thread aguarda uma decisão: responda com input.respond e o interrupt_id pendente")
            if kind == "retry":
                if status != "error":
                    raise Conflict("só uma thread em erro pode ser retomada sem entrada")
            elif status == "error":
                raise Conflict("a última execução terminou em erro: envie run.start sem input para retomar do último "
                               "checkpoint")
            elif thread["started"]:
                raise Conflict("a frente desta thread já foi iniciada" + (f" e terminou em {thread['final_state']!r}"
                               if thread["final_state"] else "") + ": crie outra thread para uma frente nova")
            elif max_active is not None:
                active = int(conn.execute(
                    "SELECT count(*) AS n FROM threads WHERE started AND final_state IS NULL").fetchone()["n"])
                if active >= max_active:
                    raise LimitReached(active, max_active)
            run = conn.execute(
                "INSERT INTO runs (run_id, thread_id, kind, status, payload, started_by_sub, started_by) "
                "VALUES (%s, %s, %s, 'running', %s, %s, %s) RETURNING *",
                (str(uuid.uuid4()), thread_id, kind, Jsonb(payload), who.sub, who.username)).fetchone()
            conn.execute("UPDATE threads SET status = 'busy', started = true, error = NULL, updated_at = now(), "
                         "agent_id = coalesce(%s, agent_id) WHERE thread_id = %s", (agent_id, thread_id))
            return run

    def respond(self, thread_id: str, interrupt_id: str, response: Any, who: Identity) -> dict[str, Any]:
        """Registra a resposta a uma interrupção pendente e abre a execução que a processa."""
        with self.pool.connection() as conn, conn.transaction():
            thread = conn.execute("SELECT * FROM threads WHERE thread_id = %s FOR UPDATE", (thread_id,)).fetchone()
            if thread is None:
                raise NotFound(f"thread inexistente: {thread_id}")
            answered = conn.execute(
                "UPDATE interrupts SET status = 'answered', response = %s, answered_by_sub = %s, answered_by = %s, "
                "answered_at = now() WHERE thread_id = %s AND interrupt_id = %s AND status = 'pending' RETURNING *",
                (Jsonb(response), who.sub, who.username, thread_id, interrupt_id)).fetchone()
            if answered is None:
                known = conn.execute("SELECT status, answered_by FROM interrupts WHERE thread_id = %s AND interrupt_id = %s",
                                     (thread_id, interrupt_id)).fetchone()
                if known is None:
                    raise StoreError(f"interrupção desconhecida nesta thread: {interrupt_id}", "no_such_interrupt")
                detail = f"respondida por {known['answered_by']}" if known["status"] == "answered" else "substituída"
                raise StoreError(f"a interrupção {interrupt_id} não está mais pendente ({detail})", "no_such_interrupt")
            if thread["status"] != "interrupted":
                raise Conflict(f"a thread não aguarda decisão (situação: {thread['status']})")
            run = conn.execute(
                "INSERT INTO runs (run_id, thread_id, kind, status, payload, started_by_sub, started_by) "
                "VALUES (%s, %s, 'respond', 'running', %s, %s, %s) RETURNING *",
                (str(uuid.uuid4()), thread_id, Jsonb({"interrupt_id": interrupt_id, "response": response}),
                 who.sub, who.username)).fetchone()
            conn.execute("UPDATE threads SET status = 'busy', updated_at = now() WHERE thread_id = %s", (thread_id,))
            return run

    def finish_run(self, run_id: str, *, status: str, error: str | None = None,
                   interrupts: list[dict[str, Any]] | None = None, summary: dict[str, Any] | None = None,
                   final_state: str | None = None) -> dict[str, Any]:
        """Fecha a execução e deixa a thread na situação correspondente.

        `interrupts` são as interrupções com que a execução parou: {"interrupt_id", "payload"}. As que
        estavam pendentes e não voltaram deixam de valer.
        """
        thread_status = {"completed": "idle", "interrupted": "interrupted", "error": "error"}[status]
        ids = [i["interrupt_id"] for i in interrupts or []]
        with self.pool.connection() as conn, conn.transaction():
            run = conn.execute(
                "UPDATE runs SET status = %s, error = %s, finished_at = now() WHERE run_id = %s AND status = 'running' "
                "RETURNING *", (status, error, run_id)).fetchone()
            if run is None:
                raise Conflict(f"a execução {run_id} não está em andamento")
            thread_id = run["thread_id"]
            conn.execute("UPDATE interrupts SET status = 'superseded' WHERE thread_id = %s AND status = 'pending' "
                         "AND NOT (interrupt_id = ANY(%s))", (thread_id, ids))
            for item in interrupts or []:
                payload = item["payload"]
                kind = str(payload.get("tipo", "")) if isinstance(payload, dict) else ""
                conn.execute(
                    "INSERT INTO interrupts (thread_id, interrupt_id, run_id, kind, payload) VALUES (%s, %s, %s, %s, %s) "
                    "ON CONFLICT (thread_id, interrupt_id) DO UPDATE SET status = 'pending', payload = excluded.payload, "
                    "response = NULL, answered_by = NULL, answered_by_sub = NULL, answered_at = NULL "
                    "WHERE interrupts.status <> 'pending'",
                    (thread_id, item["interrupt_id"], run_id, kind, Jsonb(payload)))
            conn.execute(
                "UPDATE threads SET status = %s, error = %s, summary = summary || %s, updated_at = now(), "
                "final_state = coalesce(%s, final_state), "
                "ended_at = CASE WHEN %s::text IS NOT NULL AND ended_at IS NULL THEN now() ELSE ended_at END "
                "WHERE thread_id = %s",
                (thread_status, error if status == "error" else None, Jsonb(summary or {}), final_state, final_state,
                 thread_id))
            return run

    def get_run(self, run_id: str) -> dict[str, Any]:
        row = self._one("SELECT * FROM runs WHERE run_id = %s", (run_id,))
        if row is None:
            raise StoreError(f"execução inexistente: {run_id}", "no_such_run")
        return row

    def active_run(self, thread_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM runs WHERE thread_id = %s AND status = 'running'", (thread_id,))

    def running_runs(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM runs WHERE status = 'running' ORDER BY created_at")

    def last_run(self, thread_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM runs WHERE thread_id = %s ORDER BY created_at DESC LIMIT 1", (thread_id,))

    # --- interrupções ---------------------------------------------------------------------------
    def pending_interrupts(self, thread_id: str | None = None) -> list[dict[str, Any]]:
        where, params = ("AND i.thread_id = %s", (thread_id,)) if thread_id else ("", ())
        return self._all(
            "SELECT i.*, t.summary, t.agent_id FROM interrupts i JOIN threads t USING (thread_id) "
            f"WHERE i.status = 'pending' {where} ORDER BY i.created_at, i.interrupt_id", params)

    def get_interrupt(self, thread_id: str, interrupt_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM interrupts WHERE thread_id = %s AND interrupt_id = %s", (thread_id, interrupt_id))

    # --- eventos --------------------------------------------------------------------------------
    def append_event(self, thread_id: str, method: str, params: dict[str, Any], *, run_id: str | None = None) -> dict[str, Any]:
        """Grava um evento com o próximo número de sequência da thread e devolve o envelope do protocolo."""
        row = self._one(
            "WITH s AS (UPDATE threads SET last_seq = last_seq + 1 WHERE thread_id = %s RETURNING last_seq) "
            "INSERT INTO events (thread_id, seq, channel, method, run_id, params) "
            "SELECT %s, s.last_seq, %s, %s, %s, %s FROM s RETURNING seq",
            (thread_id, thread_id, channel_of(method), method, run_id, Jsonb(params)))
        if row is None:
            raise NotFound(f"thread inexistente: {thread_id}")
        return envelope(row["seq"], method, params)

    def events_since(self, thread_id: str, since: int = 0, *, limit: int = 500) -> list[dict[str, Any]]:
        """Eventos com sequência maior que `since`, em ordem, de todos os canais (o filtro é de quem entrega)."""
        rows = self._all("SELECT seq, channel, method, params FROM events WHERE thread_id = %s AND seq > %s "
                         "ORDER BY seq LIMIT %s", (thread_id, since, limit))
        return [{**envelope(r["seq"], r["method"], r["params"]), "channel": r["channel"]} for r in rows]

    def purge_events(self, retention_days: int) -> int:
        """Remove os eventos das frentes encerradas há mais de `retention_days` dias. Devolve quantos."""
        with self.pool.connection() as conn:
            cur = conn.execute(
                "DELETE FROM events e USING threads t WHERE e.thread_id = t.thread_id AND t.ended_at IS NOT NULL "
                "AND t.ended_at < now() - make_interval(days => %s)", (retention_days,))
            return cur.rowcount

    # --- sessões --------------------------------------------------------------------------------
    def create_session(self, who: Identity, ttl_s: int) -> str:
        """Cria a sessão e devolve o identificador, que só o cookie guarda (o banco guarda o hash)."""
        session_id = secrets.token_urlsafe(32)
        self._one("INSERT INTO sessions (session_hash, sub, username, roles, expires_at) "
                  "VALUES (%s, %s, %s, %s, now() + make_interval(secs => %s)) RETURNING 1",
                  (_session_hash(session_id), who.sub, who.username, Jsonb(list(who.roles)), ttl_s))
        return session_id

    def get_session(self, session_id: str) -> Identity | None:
        row = self._one("SELECT sub, username, roles FROM sessions WHERE session_hash = %s AND expires_at > now()",
                        (_session_hash(session_id),))
        return Identity(row["sub"], row["username"], tuple(row["roles"])) if row else None

    def delete_session(self, session_id: str) -> bool:
        return self._one("DELETE FROM sessions WHERE session_hash = %s RETURNING 1", (_session_hash(session_id),)) is not None

    def purge_sessions(self) -> int:
        with self.pool.connection() as conn:
            return conn.execute("DELETE FROM sessions WHERE expires_at <= now()").rowcount


def envelope(seq: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Evento no envelope do Agent Protocol (`event_id` vai também no campo `id:` do SSE)."""
    return {"type": "event", "event_id": str(seq), "seq": int(seq), "method": method, "params": params}
