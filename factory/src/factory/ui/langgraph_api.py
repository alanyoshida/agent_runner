"""Adaptador da API local do `langgraph dev` usada pela interface (langgraph-api 0.19.x).

Concentra aqui os caminhos e formatos da API, para que uma mudança de versão afete um módulo só.
"""

from __future__ import annotations

from typing import Any

import httpx

GRAPH_ID = "frente"


class LangGraphUnavailable(RuntimeError):
    pass


class LangGraphAPI:
    def __init__(self, base_url: str, *, transport: httpx.BaseTransport | None = None, timeout: float = 30) -> None:
        self.base_url = base_url
        self._client = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)
        self._assistant: str | None = None
        self._graph: dict[str, Any] | None = None

    def close(self) -> None:
        self._client.close()

    def _req(self, method: str, path: str, **kw) -> Any:
        try:
            resp = self._client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise LangGraphUnavailable(f"langgraph dev fora do ar em {self.base_url}: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise LangGraphUnavailable(f"{method} {path} -> HTTP {resp.status_code}: {resp.text[:200]}")
        return resp.json() if resp.content else None

    def assistant_id(self) -> str:
        if self._assistant is None:
            found = [a for a in self._req("POST", "/assistants/search", json={"graph_id": GRAPH_ID, "limit": 10})
                     if a.get("graph_id") == GRAPH_ID]
            if not found:
                raise LangGraphUnavailable(f"o grafo {GRAPH_ID!r} não está registrado no langgraph dev")
            self._assistant = found[0]["assistant_id"]
        return self._assistant

    def graph(self) -> dict[str, Any]:
        if self._graph is None:
            self._graph = self._req("GET", f"/assistants/{self.assistant_id()}/graph")
        return self._graph

    def threads(self, limit: int = 100) -> list[dict[str, Any]]:
        return self._req("POST", "/threads/search", json={"limit": limit, "sort_by": "updated_at", "sort_order": "desc"})

    def thread(self, thread_id: str) -> dict[str, Any]:
        return self._req("GET", f"/threads/{thread_id}")

    def state(self, thread_id: str) -> dict[str, Any]:
        return self._req("GET", f"/threads/{thread_id}/state")

    def history(self, thread_id: str, limit: int = 500) -> list[dict[str, Any]]:
        return self._req("POST", f"/threads/{thread_id}/history", json={"limit": limit})

    def create_thread(self) -> str:
        return self._req("POST", "/threads", json={})["thread_id"]

    def start(self, thread_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Inicia a frente sem esperar a execução (o grafo roda em segundo plano no langgraph dev)."""
        return self._req("POST", f"/threads/{thread_id}/runs", json={"assistant_id": GRAPH_ID, "input": payload})

    def resume(self, thread_id: str, value: Any) -> dict[str, Any]:
        return self._req("POST", f"/threads/{thread_id}/runs",
                         json={"assistant_id": GRAPH_ID, "command": {"resume": value}})
