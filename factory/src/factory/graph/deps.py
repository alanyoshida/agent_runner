"""Dependências externas dos nós do grafo: sandbox, driver, Agente de Produto e gateway.

Os nós falam só com esta interface. `RealDeps` usa Docker, OpenCode e LiteLLM; os testes usam fakes.
Nada aqui guarda estado entre nós além de caches que podem ser refeitos: depois de um reinício,
`open(run_id)` reencontra o sandbox pelo `sandbox.json`.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

from factory import sandbox as sbx
from factory.config import SANDBOX_PROVIDERS, Settings
from factory.gateway import Gateway
from factory.product import GatewayLLM, ProductAgent
from factory.session import HttpOpenCodeAPI, SessionDriver

Progress = Callable[[dict[str, Any]], None]


class SandboxHandle(Protocol):
    run_id: str

    @property
    def workspace(self) -> Path: ...
    @property
    def run_dir(self) -> Path: ...
    def exec(self, *cmd: str, timeout: float = 600) -> Any: ...


class Deps(Protocol):
    settings: Settings

    def provision(self, run_id: str, repo: Path) -> SandboxHandle: ...
    def open(self, run_id: str, progress: Progress | None = None) -> contextlib.AbstractContextManager[tuple[SandboxHandle, SessionDriver]]: ...
    def product(self, run_id: str) -> ProductAgent: ...
    def review_model(self) -> dict[str, str]: ...
    def spend(self, run_id: str, *, settled: bool = False) -> dict[str, float]: ...
    def transcripts(self, run_id: str, sessions: dict[str, str]) -> tuple[dict[str, list], dict[str, str]]: ...
    def teardown(self, run_id: str) -> None: ...


class RealDeps:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    @property
    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = Settings.load()
        return self._settings

    def _gateway(self) -> Gateway:
        return Gateway(self.settings.litellm_url, self.settings.litellm_master_key)

    def _run_dir(self, run_id: str) -> Path:
        return (self.settings.runs_dir / run_id).resolve()

    def provision(self, run_id: str, repo: Path) -> sbx.Sandbox:
        try:
            return sbx.attach(run_id, self.settings.runs_dir)  # reexecução depois de um reinício
        except sbx.SandboxLost:
            pass
        with self._gateway() as gw:
            return sbx.provision(run_id, repo, self.settings, gw)

    @contextlib.contextmanager
    def open(self, run_id: str, progress: Progress | None = None) -> Iterator[tuple[sbx.Sandbox, SessionDriver]]:
        sandbox = sbx.attach(run_id, self.settings.runs_dir)
        api = HttpOpenCodeAPI(sandbox.base_url, sandbox.auth)
        try:
            yield sandbox, SessionDriver(api, sandbox.run_dir / "events.jsonl", progress=progress)
        finally:
            api.close()

    def _keys(self, run_id: str) -> dict[str, str]:
        path = self._run_dir(run_id) / sbx.SANDBOX_FILE
        if not path.exists():
            return {}
        return json.loads(path.read_text()).get("keys", {})

    def product(self, run_id: str) -> ProductAgent:
        key = self._keys(run_id).get("product", "")
        s = self.settings
        return ProductAgent(GatewayLLM(s.litellm_url, key, s.alias("product"), timeout=s.product_timeout_s,
                                       max_tokens=s.product_max_tokens, reasoning=s.product_reasoning))

    def review_model(self) -> dict[str, str]:
        return {"providerID": SANDBOX_PROVIDERS["review"], "modelID": self.settings.alias("review")}

    def spend(self, run_id: str, *, settled: bool = False) -> dict[str, float]:
        out: dict[str, float] = {}
        with self._gateway() as gw:
            for role, key in self._keys(run_id).items():
                try:
                    s = gw.settled_spend(key) if settled else gw.spend(key)
                    out[role] = round(s.spend_usd, 6)
                except Exception:  # chave já revogada ou gateway fora: o relatório registra o que der
                    continue
        return out

    def transcripts(self, run_id: str, sessions: dict[str, str]) -> tuple[dict[str, list], dict[str, str]]:
        """Histórico de cada sessão (nome -> sessão). Devolve (gravadas, falhas por nome)."""
        info = sbx.read_info(self._run_dir(run_id))
        if info is None:
            return {}, {name: "sandbox não existe mais" for name in sessions}
        ok, errors = {}, {}
        for name, sid in sessions.items():
            try:
                ok[name] = sbx.session_messages(info, sid)
            except Exception as exc:  # sandbox parado, sessão inexistente, rede
                errors[name] = f"{type(exc).__name__}: {exc}"[:300]
        return ok, errors

    def teardown(self, run_id: str) -> None:
        run_dir = self._run_dir(run_id)
        with self._gateway() as gw:
            sbx.cleanup_run(run_id, run_dir, gw)
