"""Dependências externas dos nós de um fluxo: sandbox com saída controlada, driver de sessão e gateway.

Os nós falam só com esta interface. `RealFlowDeps` usa Docker, OpenCode e LiteLLM; os testes usam fakes.
Depois de um reinício, `open(run_id)` reencontra o sandbox pelo `sandbox.json` e recria a saída se preciso.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

from factory import sandbox as sbx
from factory.config import MOCK_MODEL, Settings
from factory.gateway import Gateway
from factory.session import HttpOpenCodeAPI, SessionDriver

Progress = Callable[[dict[str, Any]], None]


class FlowDeps(Protocol):
    settings: Settings

    def provision(self, run_id: str, *, image: str, agents: dict[str, Any], scope: str | None) -> Any: ...
    def open(self, run_id: str, progress: Progress | None = None) -> contextlib.AbstractContextManager[tuple[Any, Any]]: ...
    def spend(self, run_id: str, *, settled: bool = False) -> dict[str, float]: ...
    def teardown(self, run_id: str) -> None: ...
    def scope_summary(self, scope: str) -> dict[str, Any]: ...


class RealFlowDeps:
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

    def provision(self, run_id: str, *, image: str, agents: dict[str, Any], scope: str | None) -> sbx.Sandbox:
        try:
            return sbx.attach(run_id, self.settings.runs_dir)  # reexecução depois de um reinício
        except sbx.SandboxLost:
            pass
        if self.settings.model_mode == MOCK_MODEL:
            # Como na frente: com FACTORY_MODEL_MODE=mock-model, todo agente usa o modelo falso do gateway.
            agents = {name: doc.model_copy(update={"spec": doc.spec.model_copy(update={"model": MOCK_MODEL})})
                      for name, doc in agents.items()}
        with self._gateway() as gw:
            return sbx.provision_flow(run_id, self.settings, gw, image=image, agents=agents, scope=scope,
                                      extra_networks=tuple(self.settings.flow_lab_networks))

    @contextlib.contextmanager
    def open(self, run_id: str, progress: Progress | None = None) -> Iterator[tuple[sbx.Sandbox, SessionDriver]]:
        sandbox = sbx.attach(run_id, self.settings.runs_dir)
        api = HttpOpenCodeAPI(sandbox.base_url, sandbox.auth)
        try:
            yield sandbox, SessionDriver(api, sandbox.run_dir / "events.jsonl", progress=progress)
        finally:
            api.close()

    def spend(self, run_id: str, *, settled: bool = False) -> dict[str, float]:
        path = self._run_dir(run_id) / sbx.SANDBOX_FILE
        keys = json.loads(path.read_text()).get("keys", {}) if path.exists() else {}
        out: dict[str, float] = {}
        with self._gateway() as gw:
            for agent, key in keys.items():
                try:
                    s = gw.settled_spend(key) if settled else gw.spend(key)
                    out[agent] = round(s.spend_usd, 6)
                except Exception:  # chave já revogada ou gateway fora: o relatório registra o que der
                    continue
        return out

    def teardown(self, run_id: str) -> None:
        with self._gateway() as gw:
            sbx.cleanup_run(run_id, self._run_dir(run_id), gw)

    def egress_record(self, run_id: str) -> dict[str, list[str]] | None:
        """O registro da saída controlada do Run (destinos contatados e bloqueados), antes de removê-la."""
        from factory.flows import egress

        plan = egress.load(self._run_dir(run_id))
        return egress.record(plan) if plan else None

    def scope_summary(self, scope: str) -> dict[str, Any]:
        """Endereços e exclusões do escopo, para o contexto dos portões."""
        from factory.flows import egress

        s = egress.summary(scope, tuple(self.settings.flow_lab_networks))
        return {"cidr": s["cidr"], "enderecos": s["addresses"], "excluidos": s["excluded_inside"]}
