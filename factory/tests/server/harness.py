"""Servidor de execuções de verdade para os testes: `build_context` sobre o Postgres de teste, o grafo da
frente com as dependências falsas, o emissor OIDC falso e o uvicorn numa porta livre de 127.0.0.1.

Os testes falam com ele por HTTP, com token `Bearer` assinado pelo emissor falso.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Iterator

import httpx
import uvicorn

from factory.server import startup
from factory.server.app import create_app

from flows.flow_support import FakeAgents, FakeFlowDeps
from graph_support import FakeDeps, FakeProduct, FakeServer, make_target

ITEM = "---\nid: item-1\ntitle: Marcar tarefa como concluída\n---\n\nAdicionar o comando `done <id>`.\n"


class GatedDeps(FakeDeps):
    """Dependências falsas em que o provisionamento pode ser segurado, para medir o que acontece antes dele."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.gate = threading.Event()
        self.gate.set()

    def provision(self, run_id, repo):
        assert self.gate.wait(20), "o teste não liberou o provisionamento"
        return super().provision(run_id, repo)


class Site:
    def __init__(self, tmp_path: Path, database_url: str, issuer: Any, script: dict[str, list] | None = None,
                 product: FakeProduct | None = None, *, fake_server: FakeServer | None = None,
                 flow_script: dict[str, list] | None = None, seed: bool = False, **overrides: Any) -> None:
        self.tmp, self.database_url, self.issuer = tmp_path, database_url, issuer
        self.fake = fake_server or FakeServer(script=script or {})
        self.flow_agents = FakeAgents(flow_script or {})
        self.seed = seed  # o servidor de verdade sempre cadastra o fluxo de exemplo; os testes, só quando pedem
        self.product = product or FakeProduct()
        self.repos_file = tmp_path / "repos.toml"
        if not self.repos_file.exists():
            self.repo = make_target(tmp_path)
            self.repos_file.write_text(f'[repos]\ntoy = "{self.repo}"\n')
        else:
            self.repo = tmp_path / "alvo"
        self.overrides = overrides
        self.ctx = None
        self.server = None
        self._worker = None
        self.up()

    # --- ciclo de vida --------------------------------------------------------------------------
    def up(self) -> None:
        self.deps = GatedDeps(self.fake, self.tmp / "runs", self.product)
        self.flow_deps = FakeFlowDeps(self.tmp / "runs", self.flow_agents)
        cfg = self.issuer.settings(database_url=self.database_url, repos_file=self.repos_file,
                                   panel_dist=self.tmp / "dist", **self.overrides)
        self.ctx = startup.build_context(cfg, deps=self.deps, flow_deps=self.flow_deps, seed=self.seed)
        self.ctx.stream_keepalive_s = 0.5
        config = uvicorn.Config(create_app(self.ctx), host="127.0.0.1", port=0, log_level="warning",
                                timeout_graceful_shutdown=1)
        self.server = uvicorn.Server(config)
        self._worker = threading.Thread(target=self.server.run, daemon=True, name="servidor-de-teste")
        self._worker.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            assert time.monotonic() < deadline and self._worker.is_alive(), "o servidor de teste não subiu"
            time.sleep(0.01)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.http = httpx.Client(base_url=self.url, headers=self.issuer.bearer("ana", exp_in=3600), timeout=20)

    def down(self) -> None:
        """Para o servidor como um encerramento normal: fecha o pool e solta a trava de instância."""
        if self.server is None:
            return
        self.http.close()
        self.server.should_exit = True
        self._worker.join(10)
        self.server = None

    def restart(self) -> None:
        self.down()
        self.up()

    # --- atalhos --------------------------------------------------------------------------------
    def as_user(self, username: str, **kw: Any) -> dict[str, str]:
        return self.issuer.bearer(username, exp_in=3600, **kw)

    def new_thread(self, **kw: Any) -> str:
        response = self.http.post("/threads", json={}, **kw)
        assert response.status_code == 200, response.text
        return response.json()["thread_id"]

    def command(self, thread_id: str, method: str, params: dict[str, Any] | None = None, **kw: Any) -> httpx.Response:
        return self.http.post(f"/threads/{thread_id}/commands", json={"id": 1, "method": method, "params": params or {}}, **kw)

    def start(self, thread_id: str | None = None, *, repo: str = "toy", item: str = ITEM, **kw: Any) -> str:
        thread_id = thread_id or self.new_thread()
        response = self.command(thread_id, "run.start", {
            "assistant_id": "frente", "input": {"item": item, "resumo_decisoes": "", "repositorio": repo}}, **kw)
        assert response.status_code == 200, response.text
        return thread_id

    def save(self, coll: str, document: dict[str, Any], **kw: Any) -> dict[str, Any]:
        response = self.http.post(f"/api/catalog/{coll}", json={"document": document}, **kw)
        assert response.status_code == 200, response.text
        return response.json()

    def start_flow(self, template: str, arguments: dict[str, Any], thread_id: str | None = None,
                   version: int | None = None, **kw: Any) -> str:
        thread_id = thread_id or self.new_thread()
        body: dict[str, Any] = {"arguments": arguments, **({"version": version} if version else {})}
        response = self.command(thread_id, "run.start", {"assistant_id": template, "input": body}, **kw)
        assert response.status_code == 200, response.text
        return thread_id

    def respond(self, thread_id: str, interrupt_id: str, response: Any, **kw: Any) -> httpx.Response:
        return self.command(thread_id, "input.respond", {"interrupt_id": interrupt_id, "response": response}, **kw)

    def thread(self, thread_id: str) -> dict[str, Any]:
        response = self.http.get(f"/threads/{thread_id}")
        assert response.status_code == 200, response.text
        return response.json()

    def wait(self, thread_id: str, *statuses: str, timeout: float = 60) -> dict[str, Any]:
        """Espera a thread chegar a uma das situações e devolve o estado dela."""
        deadline = time.monotonic() + timeout
        while True:
            thread = self.thread(thread_id)
            if thread["status"] in statuses:
                return thread
            assert time.monotonic() < deadline, f"a thread ficou em {thread['status']!r}, esperava {statuses}: {thread}"
            time.sleep(0.05)

    def pending(self, thread_id: str) -> dict[str, Any]:
        (interrupt,) = self.wait(thread_id, "interrupted")["interrupts"]
        return interrupt

    def events(self, thread_id: str, since: int = 0) -> list[dict[str, Any]]:
        return self.ctx.store.events_since(thread_id, since, limit=5000)

    def stream(self, thread_id: str, *, channels: list[str] | None = None, since: int | None = None,
               timeout: float = 20, idle_s: float | None = None) -> Iterator[dict[str, Any]]:
        """Abre o fluxo SSE da thread e entrega os eventos à medida que chegam. Feche o gerador para desconectar.

        Com `idle_s`, o gerador termina quando passa esse tempo sem evento (os pings do servidor, a cada
        meio segundo nos testes, mantêm a leitura acordada)."""
        body: dict[str, Any] = {}
        if channels is not None:
            body["channels"] = channels
        if since is not None:
            body["since"] = since
        with self.http.stream("POST", f"/threads/{thread_id}/stream", json=body, timeout=timeout) as response:
            assert response.status_code == 200, response.read()
            assert response.headers["content-type"].startswith("text/event-stream")
            fields: dict[str, str] = {}
            last_event = time.monotonic()
            for line in response.iter_lines():
                if idle_s is not None and time.monotonic() - last_event > idle_s:
                    return
                if line.startswith(":"):
                    continue
                if line == "":
                    if "data" in fields:
                        envelope = json.loads(fields["data"])
                        assert fields["id"] == str(envelope["seq"]) and fields["event"] == envelope["method"]
                        last_event = time.monotonic()
                        yield envelope
                    fields = {}
                    continue
                key, _, value = line.partition(": ")
                fields[key] = value
