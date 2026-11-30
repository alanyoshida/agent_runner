"""Aplicação HTTP do servidor de execuções: recorte do Agent Protocol e rotas próprias (design D2).

Rotas do protocolo: `/threads`, `/threads/{id}/commands`, `/threads/{id}/stream`, `/runs/{id}/cancel` e
`/agents`. O que o protocolo não cobre fica em `/api`. Tudo exige identidade (`IdentityMiddleware`); as
únicas rotas abertas são `/health` e as do login.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from factory.config import ServerSettings
from factory.server import auth as auth_module
from factory.server.agents import PROTOCOL_VERSION, Agent
from factory.flows.catalog import Catalog
from factory.server.auth import Auth, IdentityMiddleware, identity_of
from factory.server.catalog_api import catalog_routes
from factory.server.executor import Broker, Executor
from factory.server.repos import Repos
from factory.server.store import CHANNELS, Conflict, LimitReached, NotFound, Store, StoreError

log = logging.getLogger("factory.server")

PROTOCOL_PREFIXES = ("/threads", "/runs", "/agents", "/store")
UNSUPPORTED_COMMANDS = ("input.inject", "subscription.subscribe", "subscription.unsubscribe", "subscription.reconnect",
                        "agent.getTree", "state.listCheckpoints", "state.fork")
UNSUPPORTED_CHANNELS = ("values", "updates", "messages", "tools", "checkpoints")
CSP = "default-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; object-src 'none'"
SECURITY_HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                    "X-Frame-Options": "DENY"}
STREAM_KEEPALIVE_S = 15.0
ERROR_STATUS = {"invalid_argument": 400, "unknown_command": 400, "not_supported": 501, "not_found": 404,
                "no_such_run": 404, "no_such_interrupt": 404, "permission_denied": 403, "unknown_error": 500}


@dataclass
class ServerContext:
    settings: ServerSettings
    store: Store
    auth: Auth
    agents: Any  # AgentRegistry (ou um dict de agentes, nos testes)
    executor: Executor
    repos: Repos
    broker: Broker = field(default_factory=Broker)
    catalog: Catalog | None = None
    on_shutdown: list[Callable[[], None]] = field(default_factory=list)
    maintenance_interval_s: float = 3600.0
    stream_keepalive_s: float = STREAM_KEEPALIVE_S


class ApiError(Exception):
    def __init__(self, code: str, message: str, *, status: int | None = None, command_id: Any = None,
                 details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.command_id, self.details = code, message, command_id, details or {}
        self.status = status or ERROR_STATUS.get(code, 400)


def error_body(code: str, message: str, command_id: Any = None, details: dict[str, Any] | None = None) -> dict[str, Any]:
    protocol_code = code if code in ERROR_STATUS and code != "not_found" else "invalid_argument"
    return {"type": "error", "id": command_id, "error": protocol_code, "message": message, **(details or {})}


def _from_store(exc: StoreError, command_id: Any = None) -> ApiError:
    details = {"active": exc.active, "limit": exc.limit} if isinstance(exc, LimitReached) else None
    status = 409 if isinstance(exc, Conflict) else None
    return ApiError(exc.code, str(exc), status=status, command_id=command_id, details=details)


class SecurityHeaders:
    """Põe a política de segurança de conteúdo e os cabeçalhos de proteção em toda resposta."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                present = {k.lower() for k, _ in message.get("headers", [])}
                extra = [(k.lower().encode(), v.encode()) for k, v in SECURITY_HEADERS.items() if k.lower().encode() not in present]
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app(ctx: ServerContext) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        auth_module.install_log_filters()
        ctx.broker.bind(asyncio.get_running_loop())
        resumed = await run_in_threadpool(ctx.executor.resume_pending)
        if resumed:
            log.info("%d execução(ões) retomada(s) do último checkpoint", len(resumed))
        maintenance = asyncio.create_task(_maintenance(ctx))
        try:
            yield
        finally:
            maintenance.cancel()
            for fn in ctx.on_shutdown:
                with contextlib.suppress(Exception):
                    fn()

    auth_module.install_log_filters()
    app = FastAPI(title="Servidor de execuções da fábrica", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.ctx = ctx
    # A ordem de execução é a inversa da de registro: cabeçalhos por fora, depois o cookie do fluxo de
    # login (só usado em /auth), depois a identidade.
    app.add_middleware(IdentityMiddleware, auth=ctx.auth)
    app.add_middleware(SessionMiddleware, secret_key=ctx.settings.session_key, session_cookie=auth_module.LOGIN_STATE_COOKIE,
                       max_age=600, path="/auth", same_site="lax", https_only=ctx.settings.public_https)
    app.add_middleware(SecurityHeaders)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(error_body(exc.code, exc.message, exc.command_id, exc.details), status_code=exc.status)

    @app.exception_handler(StoreError)
    async def store_error(request: Request, exc: StoreError) -> JSONResponse:
        return await api_error(request, _from_store(exc))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        path = request.url.path
        if exc.status_code in (404, 405) and path.startswith(PROTOCOL_PREFIXES):
            # Rota do Agent Protocol fora do recorte: dizer que não é suportada, nunca ignorar.
            return JSONResponse(error_body("not_supported", f"{request.method} {path} está fora do recorte do Agent "
                                           f"Protocol {PROTOCOL_VERSION} que este servidor atende"), status_code=501)
        return JSONResponse(error_body("invalid_argument", str(exc.detail)), status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.exception("erro não tratado em %s %s", request.method, request.url.path)
        return JSONResponse(error_body("unknown_error", "erro interno do servidor"), status_code=500)

    _auth_routes(app, ctx)
    _protocol_routes(app, ctx)
    _extra_routes(app, ctx)
    catalog_routes(app, ctx)
    _panel_routes(app, ctx)
    return app


async def _maintenance(ctx: ServerContext) -> None:
    """Remove eventos de frentes encerradas além do prazo e sessões vencidas."""
    while True:
        try:
            removed = await run_in_threadpool(ctx.store.purge_events, ctx.settings.event_retention_days)
            await run_in_threadpool(ctx.store.purge_sessions)
            if removed:
                log.info("%d evento(s) de frentes encerradas removido(s) pelo prazo de retenção", removed)
        except Exception:
            log.exception("a manutenção periódica falhou")
        await asyncio.sleep(ctx.maintenance_interval_s)


# --- login e saúde ------------------------------------------------------------------------------
def _auth_routes(app: FastAPI, ctx: ServerContext) -> None:
    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    app.add_api_route("/auth/login", ctx.auth.login, methods=["GET"])
    app.add_api_route("/auth/callback", ctx.auth.callback, methods=["GET"])
    app.add_api_route("/auth/logout", ctx.auth.logout, methods=["POST"])
    app.add_api_route("/auth/logged-out", ctx.auth.logged_out, methods=["GET"])


# --- Agent Protocol -----------------------------------------------------------------------------
def thread_view(row: dict[str, Any], *, interrupts: list[dict[str, Any]] | None = None,
                values: dict[str, Any] | None = None) -> dict[str, Any]:
    out = {
        "thread_id": row["thread_id"], "agent_id": row["agent_id"] or None, "status": row["status"],
        "created_at": row["created_at"].isoformat(), "updated_at": row["updated_at"].isoformat(),
        "metadata": {**row["metadata"], "created_by": row["created_by"]},
        "summary": row["summary"], "final_state": row["final_state"], "error": row["error"],
        "ended_at": row["ended_at"].isoformat() if row["ended_at"] else None,
    }
    if interrupts is not None:
        out["interrupts"] = [interrupt_view(i) for i in interrupts]
    if values is not None:
        out["values"] = values
    return out


def interrupt_view(row: dict[str, Any]) -> dict[str, Any]:
    return {"interrupt_id": row["interrupt_id"], "thread_id": row["thread_id"], "kind": row["kind"],
            "payload": row["payload"], "created_at": row["created_at"].isoformat()}


def _protocol_routes(app: FastAPI, ctx: ServerContext) -> None:
    store, executor = ctx.store, ctx.executor

    def agent_of(agent_id: Any) -> Agent:
        if not isinstance(agent_id, str) or agent_id not in ctx.agents:
            raise ApiError("invalid_argument", f"grafo desconhecido: {agent_id!r} (servidos: {', '.join(ctx.agents)})")
        return ctx.agents[agent_id]

    def graph_state(thread: dict[str, Any]) -> Any:
        agent = agent_for_thread(ctx, thread)
        if agent is None:
            return None
        return agent.graph.get_state({"configurable": {"thread_id": thread["thread_id"]}})

    @app.post("/threads")
    def create_thread(request: Request, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        metadata = body.get("metadata") or {}
        if not isinstance(metadata, dict):
            raise ApiError("invalid_argument", "`metadata` precisa ser um objeto")
        thread_id = body.get("thread_id")
        if thread_id is not None and (not isinstance(thread_id, str) or not 8 <= len(thread_id) <= 64
                                      or not thread_id.replace("-", "").isalnum()):
            raise ApiError("invalid_argument", "`thread_id` precisa ter de 8 a 64 letras, números ou hífens")
        row = store.create_thread(identity_of(request), metadata=metadata, thread_id=thread_id)
        return thread_view(row, interrupts=[])

    @app.get("/threads/{thread_id}")
    def get_thread(thread_id: str) -> dict[str, Any]:
        row = store.get_thread(thread_id)
        state = graph_state(row)
        values = jsonable_encoder(dict(state.values)) if state is not None else {}
        return thread_view(row, interrupts=store.pending_interrupts(thread_id), values=values)

    @app.post("/threads/search")
    def search_threads(body: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        body = body or {}
        limit, offset = body.get("limit", 50), body.get("offset", 0)
        if not isinstance(limit, int) or not isinstance(offset, int) or not 1 <= limit <= 200 or offset < 0:
            raise ApiError("invalid_argument", "`limit` vai de 1 a 200 e `offset` não pode ser negativo")
        rows = store.search_threads(status=body.get("status"), limit=limit, offset=offset)
        pending: dict[str, list[dict[str, Any]]] = {}
        for item in store.pending_interrupts():
            pending.setdefault(item["thread_id"], []).append(item)
        return [thread_view(r, interrupts=pending.get(r["thread_id"], [])) for r in rows]

    @app.post("/threads/{thread_id}/commands")
    def command(thread_id: str, request: Request, body: dict[str, Any]) -> dict[str, Any]:
        command_id, method, params = body.get("id"), body.get("method"), body.get("params") or {}
        who = identity_of(request)
        if not isinstance(params, dict):
            raise ApiError("invalid_argument", "`params` precisa ser um objeto", command_id=command_id)
        try:
            if method == "run.start":
                result = _run_start(thread_id, params, who)
            elif method == "input.respond":
                result = _input_respond(thread_id, params, who)
            elif method == "state.get":
                result = _state_get(thread_id, params)
            elif method in UNSUPPORTED_COMMANDS:
                raise ApiError("not_supported", f"o comando {method} não é suportado por este servidor")
            else:
                raise ApiError("unknown_command", f"comando desconhecido: {method!r}")
        except StoreError as exc:
            raise _from_store(exc, command_id) from None
        except ApiError as exc:
            exc.command_id = command_id
            raise
        return {"type": "success", "id": command_id, "result": result}

    def _refuse_overrides(params: dict[str, Any], allowed: set[str]) -> None:
        extra = sorted(k for k in params if k not in allowed)
        if extra:
            raise ApiError("not_supported", f"parâmetro não suportado: {', '.join(extra)}")

    def _run_start(thread_id: str, params: dict[str, Any], who: Any) -> dict[str, Any]:
        _refuse_overrides(params, {"assistant_id", "agent_id", "input"})
        raw_input = params.get("input")
        if raw_input is None:  # retomar, do último checkpoint, uma thread cuja execução terminou em erro
            thread = store.get_thread(thread_id)
            if not thread["agent_id"]:
                raise ApiError("invalid_argument", "`input` é obrigatório para iniciar uma frente")
            run = store.start_run(thread_id, who, kind="retry", payload={})
            agent = ctx.agents[thread["agent_id"]]
        else:
            agent = agent_of(params.get("assistant_id") or params.get("agent_id"))
            store.get_thread(thread_id)
            if getattr(ctx.agents, "is_flow", lambda _: False)(agent.agent_id):
                run = _start_flow(thread_id, agent.agent_id, raw_input, who)
            else:
                graph_input, summary = agent.prepare_input(raw_input, ctx.repos)
                run = store.start_run(thread_id, who, kind="start", payload={"input": graph_input},
                                      max_active=ctx.settings.max_active_fronts, agent_id=agent.agent_id)
                store.update_summary(thread_id, {**summary, "iniciada_por": who.username})
        executor.emit(thread_id, "lifecycle", {"event": "started", "run_id": run["run_id"], "by": who.username},
                      run_id=run["run_id"])
        executor.submit(run, agent.agent_id)
        return {"run_id": run["run_id"]}

    def _start_flow(thread_id: str, name: str, raw_input: Any, who: Any) -> dict[str, Any]:
        """Run de um template: confere os argumentos antes de qualquer efeito, abre a execução e congela as
        versões (a do template e as dos agentes vigentes agora)."""
        from factory.flows import model as flow_model

        if not isinstance(raw_input, dict) or set(raw_input) - {"arguments", "version"}:
            raise ApiError("invalid_argument", "a entrada de um template é `{\"arguments\": {...}}`, com `version` opcional")
        version, arguments = raw_input.get("version"), raw_input.get("arguments") or {}
        if version is not None and (not isinstance(version, int) or isinstance(version, bool) or version < 1):
            raise ApiError("invalid_argument", "`version` precisa ser um número a partir de 1")
        if not isinstance(arguments, dict):
            raise ApiError("invalid_argument", "`arguments` precisa ser um objeto")
        row = ctx.catalog.get("FlowTemplate", name, version)
        try:
            resolved_args = flow_model.resolve_arguments(flow_model.parse(row["document"], kind="FlowTemplate"), arguments)
        except flow_model.FlowValidationError as exc:
            raise ApiError("invalid_argument", "argumentos recusados: " + "; ".join(e["message"] for e in exc.errors),
                           details={"errors": exc.errors}) from None
        run = store.start_run(thread_id, who, kind="start", payload={"input": {"parameters": resolved_args}},
                              max_active=ctx.settings.max_active_fronts, agent_id=name)
        try:
            binding = ctx.catalog.bind_run(thread_id, name, row["version"], resolved_args)
        except Exception as exc:
            store.finish_run(run["run_id"], status="error", error=f"não consegui ligar o Run ao template: {exc}")
            raise
        summary = {"titulo": name, "template": name, "versao": binding.template_version,
                   "agentes": binding.agent_versions, "iniciada_por": who.username}
        scope_param = next((p for p in flow_model.parse(row["document"], kind="FlowTemplate").spec.arguments.parameters
                            if p.type == "cidr"), None)
        if scope_param is not None and scope_param.name in resolved_args:
            summary["escopo"] = resolved_args[scope_param.name]
        store.update_summary(thread_id, summary)
        return run

    def _input_respond(thread_id: str, params: dict[str, Any], who: Any) -> dict[str, Any]:
        if "responses" in params:
            raise ApiError("not_supported", "responder a várias interrupções de uma vez não é suportado")
        _refuse_overrides(params, {"namespace", "interrupt_id", "interruptId", "response"})
        interrupt_id = params.get("interrupt_id") or params.get("interruptId")
        if not isinstance(interrupt_id, str) or "response" not in params:
            raise ApiError("invalid_argument", "input.respond precisa de `interrupt_id` e `response`")
        thread = store.get_thread(thread_id)
        run = store.respond(thread_id, interrupt_id, params["response"], who)
        executor.emit(thread_id, "input.answered", {"interrupt_ids": [interrupt_id], "by": who.username},
                      run_id=run["run_id"])
        executor.emit(thread_id, "lifecycle", {"event": "started", "run_id": run["run_id"], "by": who.username},
                      run_id=run["run_id"])
        executor.submit(run, thread["agent_id"])
        return {"run_id": run["run_id"]}

    def _state_get(thread_id: str, params: dict[str, Any]) -> dict[str, Any]:
        thread = store.get_thread(thread_id)
        state = graph_state(thread)
        values = jsonable_encoder(dict(state.values)) if state is not None else {}
        keys = params.get("keys")
        if keys is not None:
            if not isinstance(keys, list):
                raise ApiError("invalid_argument", "`keys` precisa ser uma lista de nomes")
            values = {k: v for k, v in values.items() if k in keys}
        result: dict[str, Any] = {"values": values, "status": thread["status"],
                                  "next": list(state.next) if state is not None else [],
                                  "interrupts": [interrupt_view(i) for i in store.pending_interrupts(thread_id)]}
        checkpoint_id = ((state.config or {}).get("configurable") or {}).get("checkpoint_id") if state is not None else None
        if checkpoint_id:
            result["checkpoint"] = {"id": checkpoint_id}
        return result

    @app.post("/threads/{thread_id}/stream")
    async def stream(thread_id: str, request: Request, body: dict[str, Any] | None = None) -> StreamingResponse:
        body = body or {}
        channels = body.get("channels") or list(CHANNELS)
        since = body.get("since", 0)
        if not isinstance(channels, list) or not all(isinstance(c, str) for c in channels):
            raise ApiError("invalid_argument", "`channels` precisa ser uma lista de nomes de canal")
        unsupported = [c for c in channels if c in UNSUPPORTED_CHANNELS or c.startswith("custom:")]
        if unsupported:
            raise ApiError("not_supported", f"canal não suportado: {', '.join(unsupported)} (suportados: {', '.join(CHANNELS)})")
        unknown = [c for c in channels if c not in CHANNELS]
        if unknown:
            raise ApiError("invalid_argument", f"canal desconhecido: {', '.join(unknown)}")
        if not isinstance(since, int) or isinstance(since, bool) or since < 0:
            raise ApiError("invalid_argument", "`since` é o último número de sequência recebido (inteiro, a partir de 0)")
        await run_in_threadpool(store.get_thread, thread_id)  # 404 antes de abrir o fluxo
        return StreamingResponse(_event_stream(ctx, thread_id, set(channels), since, request), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})

    @app.post("/runs/{run_id}/cancel")
    def cancel(run_id: str, request: Request) -> dict[str, Any]:
        who = identity_of(request)
        run = store.get_run(run_id)
        if run["status"] != "running":
            raise ApiError("invalid_argument", f"não há etapa em andamento para interromper (a execução está {run['status']!r})",
                           status=409)
        executor.request_stop(run["thread_id"])
        executor.emit(run["thread_id"], "custom", {"tipo": "parada_pedida", "autor": who.username, "autor_id": who.sub},
                      run_id=run_id)
        log.info("parada pedida por %s para a execução %s", who.username, run_id)
        return {"run_id": run_id, "status": "cancel_requested"}

    @app.post("/agents/search")
    def search_agents() -> list[dict[str, Any]]:
        return [a.describe() for a in ctx.agents.values()]

    @app.get("/agents/{agent_id}")
    def get_agent(agent_id: str) -> dict[str, Any]:
        if agent_id not in ctx.agents:
            raise ApiError("not_found", f"grafo desconhecido: {agent_id}")
        return ctx.agents[agent_id].describe()


def sse(envelope: dict[str, Any]) -> str:
    return f"id: {envelope['seq']}\nevent: {envelope['method']}\ndata: {json.dumps(envelope, ensure_ascii=False)}\n\n"


async def _event_stream(ctx: ServerContext, thread_id: str, channels: set[str], since: int,
                        request: Request) -> AsyncIterator[str]:
    """Relê os eventos guardados a partir de `since` e segue com os novos, sem lacuna nem repetição.

    O aviso de evento novo é registrado antes de cada leitura do banco: um evento gravado entre a leitura
    e a espera acorda o laço, que relê.

    A identidade é conferida de novo a cada intervalo de espera: um fluxo aberto não sobrevive ao fim da
    sessão nem à expiração do token. O cliente reabre com `since` depois de um novo login.
    """
    loop = asyncio.get_running_loop()
    last = since
    checked = loop.time()
    yield ": aberto\n\n"
    while True:
        if loop.time() - checked >= ctx.stream_keepalive_s:
            try:
                await ctx.auth.identify(request)
            except auth_module.AuthError:
                yield "event: closed\ndata: {\"reason\": \"unauthenticated\"}\n\n"
                return
            checked = loop.time()
        waiter = ctx.broker.listen(thread_id)
        try:
            rows = await run_in_threadpool(ctx.store.events_since, thread_id, last)
            for row in rows:
                last = row["seq"]
                if row.pop("channel") in channels:
                    yield sse(row)
            if rows:
                continue
            try:
                await asyncio.wait_for(waiter.wait(), ctx.stream_keepalive_s)
            except asyncio.TimeoutError:
                yield ": ping\n\n"  # mantém a conexão viva em proxies
        finally:
            ctx.broker.unlisten(thread_id, waiter)


# --- rotas próprias -----------------------------------------------------------------------------
def agent_for_thread(ctx: ServerContext, thread: dict[str, Any]) -> Agent | None:
    """O grafo de uma thread: a frente, ou o template na versão e com os agentes congelados no início do Run."""
    agent_id = thread.get("agent_id")
    if not agent_id:
        return None
    for_thread = getattr(ctx.agents, "for_thread", None)
    if for_thread is not None:
        return for_thread(thread["thread_id"], agent_id)
    return ctx.agents.get(agent_id)


def _extra_routes(app: FastAPI, ctx: ServerContext) -> None:
    store = ctx.store

    @app.get("/api/me")
    def me(request: Request) -> dict[str, Any]:
        who = identity_of(request)
        return {"sub": who.sub, "username": who.username, "roles": list(who.roles)}

    @app.get("/api/pending")
    def pending() -> list[dict[str, Any]]:
        return [{**interrupt_view(i), "payload": None, "summary": i["summary"], "agent_id": i["agent_id"] or None}
                for i in store.pending_interrupts()]

    @app.get("/api/repos")
    def repos() -> dict[str, Any]:
        return {"repos": ctx.repos.names()}

    @app.get("/api/limits")
    def limits() -> dict[str, int]:
        return {"active": store.count_active_fronts(), "limit": ctx.settings.max_active_fronts}

    @app.get("/api/agents/{agent_id}/graph")
    def graph(agent_id: str, request: Request) -> dict[str, Any]:
        if agent_id not in ctx.agents:
            raise ApiError("not_found", f"grafo desconhecido: {agent_id}")
        raw = request.query_params.get("version")
        if raw and getattr(ctx.agents, "is_flow", lambda _: False)(agent_id):
            if not raw.isdigit():
                raise ApiError("invalid_argument", "`version` precisa ser um número a partir de 1")
            return ctx.agents.version(agent_id, int(raw)).structure()
        return ctx.agents[agent_id].structure()

    @app.get("/api/threads/{thread_id}/graph")
    def thread_graph(thread_id: str) -> dict[str, Any]:
        """O desenho do grafo que esta thread executa (num template, a versão fixada no Run)."""
        thread = store.get_thread(thread_id)
        agent = agent_for_thread(ctx, thread)
        if agent is None:
            raise ApiError("not_found", "esta thread ainda não foi iniciada")
        return agent.structure()

    @app.get("/api/threads/{thread_id}/report")
    def report(thread_id: str) -> PlainTextResponse:
        thread = store.get_thread(thread_id)
        agent = agent_for_thread(ctx, thread)
        path = None
        if agent is not None and thread["final_state"]:
            state = agent.graph.get_state({"configurable": {"thread_id": thread_id}})
            path = agent.report_path(dict(state.values))
        if path is None or not path.is_file():
            raise ApiError("not_found", "o relatório ainda não existe: a frente não terminou")
        return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")


# --- painel -------------------------------------------------------------------------------------
NO_PANEL_PAGE = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Painel não construído</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/sem-painel.css"></head>
<body><h1>O painel ainda não foi construído</h1>
<p>O servidor está no ar e a API funciona. Para ter a tela, construa o painel e recarregue esta página:</p>
<pre>cd factory/panel
npm ci
npm run build</pre>
<p>Os arquivos vão para <code>factory/panel/dist</code>, que o servidor entrega aqui. Não é preciso reiniciar.</p>
</body></html>"""
NO_PANEL_CSS = ("body{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:12vh auto;padding:0 1rem;color:#1c1e21}"
                "h1{font-size:1.4rem}pre,code{background:#f1f3f5;border-radius:6px}pre{padding:1rem}code{padding:.1rem .3rem}")


def _panel_routes(app: FastAPI, ctx: ServerContext) -> None:
    dist = ctx.settings.panel_dist

    @app.get("/sem-painel.css", include_in_schema=False)
    def no_panel_css() -> PlainTextResponse:
        return PlainTextResponse(NO_PANEL_CSS, media_type="text/css")

    static = StaticFiles(directory=dist, html=True, check_dir=False)

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def panel(path: str, request: Request) -> Any:
        if path.startswith(tuple(p.lstrip("/") for p in PROTOCOL_PREFIXES)) or path.startswith("api"):
            raise StarletteHTTPException(404, "rota inexistente")
        if not (dist / "index.html").is_file():  # conferido a cada pedido: construir o painel não exige reinício
            if path in ("", "index.html"):
                return HTMLResponse(NO_PANEL_PAGE, headers={"Cache-Control": "no-store"})
            raise StarletteHTTPException(404, "rota inexistente")
        response = await static.get_response(path or "index.html", request.scope)
        if path in ("", "index.html"):
            response.headers["Cache-Control"] = "no-cache"
        return response
