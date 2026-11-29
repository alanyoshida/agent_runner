"""Backend da interface local (design D1–D3): API JSON + SPA estática, só em 127.0.0.1.

Proteções (D2): `Host` precisa ser o endereço local da interface (barra DNS rebinding); `POST` exige o
cabeçalho `X-Factory-UI: 1` e, se houver `Origin`, que seja a própria interface (barra outros sites).
Não há cabeçalhos CORS. As credenciais dos sandboxes ficam aqui e nunca vão nas respostas (D3).
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from factory.ui import chat, view
from factory.ui.diff import DEFAULT_LIMIT, branch_diff
from factory.ui.langgraph_api import LangGraphAPI, LangGraphUnavailable

DEV_PORT = 5173


class LocalOnly:
    """Middleware ASGI das proteções do D2."""

    def __init__(self, app: ASGIApp, *, port: int, dev: bool = False) -> None:
        self.app = app
        ports = [port] + ([DEV_PORT] if dev else [])
        self.hosts = {f"{h}:{p}" for h in ("127.0.0.1", "localhost") for p in ports}
        self.origins = {f"http://{h}" for h in self.hosts}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        reason = None
        if headers.get("host") not in self.hosts:
            reason = "host não permitido"
        elif scope["method"] not in ("GET", "HEAD"):
            origin = headers.get("origin")
            if headers.get("x-factory-ui") != "1":
                reason = "cabeçalho X-Factory-UI ausente"
            elif origin is not None and origin not in self.origins:
                reason = "origem não permitida"
        if reason:
            await JSONResponse({"erro": reason}, status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def create_app(*, langgraph_url: str, runs_dir: Path, dist_dir: Path | None, port: int, dev: bool = False,
               transport: httpx.BaseTransport | None = None, diff_limit: int = DEFAULT_LIMIT) -> Starlette:
    api = LangGraphAPI(langgraph_url, transport=transport)
    runs_dir = runs_dir.resolve()

    def run_dir_of(values: dict[str, Any]) -> Path | None:
        rid = values.get("run_id")
        return (runs_dir / rid) if rid else None

    def unavailable(exc: Exception) -> JSONResponse:
        return JSONResponse({"erro": str(exc)}, status_code=502)

    def grafo(request: Request) -> JSONResponse:
        try:
            return JSONResponse(view.graph_view(api.graph()))
        except LangGraphUnavailable as exc:
            return unavailable(exc)

    def frentes(request: Request) -> JSONResponse:
        try:
            return JSONResponse([view.front_summary(t) for t in api.threads() if (t.get("values") or {}).get("item")])
        except LangGraphUnavailable as exc:
            return unavailable(exc)

    async def nova_frente(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except json.JSONDecodeError:
            return JSONResponse({"erro": "corpo JSON inválido"}, status_code=400)
        payload = {k: str(body.get(k) or "") for k in ("item", "resumo_decisoes", "repositorio")}
        if not payload["item"].strip() or not payload["repositorio"].strip():
            return JSONResponse({"erro": "informe o item e o repositório-alvo"}, status_code=400)
        try:
            tid = await run_in_threadpool(api.create_thread)
            await run_in_threadpool(api.start, tid, payload)
        except LangGraphUnavailable as exc:
            return unavailable(exc)
        return JSONResponse({"thread_id": tid}, status_code=201)

    def load(tid: str) -> tuple[dict, dict, list]:
        return api.thread(tid), api.state(tid), api.history(tid)

    def frente(request: Request) -> JSONResponse:
        tid = request.path_params["thread"]
        try:
            thread, state, history = load(tid)
            detail = view.front_detail(thread, state, history, api.graph())
        except LangGraphUnavailable as exc:
            return unavailable(exc)
        values = state.get("values") or {}
        rd = run_dir_of(values)
        if rd is not None:
            detail["sessoes"]["revisor"] = sorted(chat.reviewer_sessions(values, rd))
            detail["relatorio_existe"] = (rd / "report.md").exists()
        return JSONResponse(detail)

    async def resposta(request: Request) -> JSONResponse:
        tid = request.path_params["thread"]
        try:
            body = await request.json()
        except json.JSONDecodeError:
            return JSONResponse({"erro": "corpo JSON inválido"}, status_code=400)
        if "resposta" not in body:
            return JSONResponse({"erro": "envie {\"resposta\": ...}"}, status_code=400)
        try:
            _, value = view.pending_interrupt(await run_in_threadpool(api.state, tid))
            if value is None:
                return JSONResponse({"erro": "a frente não está em pausa"}, status_code=409)
            await run_in_threadpool(api.resume, tid, body["resposta"])
        except LangGraphUnavailable as exc:
            return unavailable(exc)
        return JSONResponse({"ok": True}, status_code=202)

    def chat_agente(request: Request) -> JSONResponse:
        tid, agente = request.path_params["thread"], request.path_params["agente"]
        try:
            values = api.state(tid).get("values") or {}
        except LangGraphUnavailable as exc:
            return unavailable(exc)
        if agente == "produto":
            return JSONResponse(chat.product_chat(values))
        rd = run_dir_of(values)
        if rd is None:
            return JSONResponse({"fonte": None, "mensagens": []})
        if agente == "dev":
            sid = values.get("sessao_dev")
        elif agente.startswith("revisor-") and agente[8:].isdigit():
            sid = chat.reviewer_sessions(values, rd).get(int(agente[8:]))
        else:
            return JSONResponse({"erro": "agente inválido"}, status_code=404)
        if not sid:
            return JSONResponse({"fonte": None, "mensagens": []})
        return JSONResponse(chat.session_chat(rd, agente, sid))

    def relatorio(request: Request) -> JSONResponse:
        try:
            values = api.state(request.path_params["thread"]).get("values") or {}
        except LangGraphUnavailable as exc:
            return unavailable(exc)
        rd = run_dir_of(values)
        if rd is None or not (rd / "report.md").exists():
            return JSONResponse({"existe": False})
        rj = rd / "report.json"
        return JSONResponse({"existe": True, "markdown": (rd / "report.md").read_text(),
                             "dados": json.loads(rj.read_text()) if rj.exists() else None})

    def diff(request: Request) -> JSONResponse:
        try:
            values = api.state(request.path_params["thread"]).get("values") or {}
        except LangGraphUnavailable as exc:
            return unavailable(exc)
        rd = run_dir_of(values)
        if rd is None or not values.get("branch"):
            return JSONResponse({"disponivel": False, "motivo": "a frente ainda não tem branch", "arquivos": [], "truncado": False})
        return JSONResponse(branch_diff(rd / "workspace", values["branch"], limit=diff_limit))

    routes = [
        Route("/api/grafo", grafo),
        Route("/api/frentes", frentes, methods=["GET"]),
        Route("/api/frentes", nova_frente, methods=["POST"]),
        Route("/api/frentes/{thread}", frente),
        Route("/api/frentes/{thread}/resposta", resposta, methods=["POST"]),
        Route("/api/frentes/{thread}/chat/{agente}", chat_agente),
        Route("/api/frentes/{thread}/relatorio", relatorio),
        Route("/api/frentes/{thread}/diff", diff),
    ]
    if dist_dir is not None:
        routes.append(Mount("/", app=StaticFiles(directory=dist_dir, html=True), name="spa"))
    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        yield
        api.close()

    return Starlette(routes=routes, middleware=[Middleware(LocalOnly, port=port, dev=dev)], lifespan=lifespan)
