"""Gateway LiteLLM: chaves virtuais por execução e papel, gasto, revogação e preço por alias.

A chave real do provedor fica só no LiteLLM. Cada papel da frente recebe uma chave virtual própria,
com orçamento próprio e metadados `run_id` e `role`; o gasto da frente sai por papel.
Não há validade por tempo: uma frente em pausa não pode perder a credencial.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx

# O httpx registra a URL de cada requisição em nível INFO, e `/key/info?key=...` carrega a chave virtual.
# A fábrica (inclusive dentro do langgraph dev) não deixa isso ir para os logs.
logging.getLogger("httpx").setLevel(logging.WARNING)

from factory.config import KEY_OWNER


class GatewayError(RuntimeError):
    pass


@dataclass(frozen=True)
class VirtualKey:
    key: str
    run_id: str
    role: str
    max_budget_usd: float


@dataclass(frozen=True)
class KeySpend:
    spend_usd: float
    max_budget_usd: float | None


@dataclass(frozen=True)
class AliasPrice:
    alias: str
    input_cost: float
    output_cost: float

    @property
    def known(self) -> bool:
        return self.input_cost > 0 and self.output_cost > 0


def _as_float(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


class Gateway:
    def __init__(self, base_url: str, master_key: str, *, timeout: float = 30.0,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.base_url = base_url
        self._client = httpx.Client(base_url=base_url, headers={"Authorization": f"Bearer {master_key}"},
                                    timeout=timeout, transport=transport)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "Gateway":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _post(self, path: str, payload: dict) -> dict:
        resp = self._client.post(path, json=payload)
        if resp.status_code >= 400:
            raise GatewayError(f"{path} -> HTTP {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    def healthy(self) -> bool:
        try:
            return self._client.get("/health/liveliness").status_code == 200
        except httpx.HTTPError:
            return False

    # --- preços --------------------------------------------------------------------------------
    def prices(self) -> dict[str, AliasPrice]:
        resp = self._client.get("/model/info")
        if resp.status_code >= 400:
            raise GatewayError(f"/model/info -> HTTP {resp.status_code}: {resp.text[:300]}")
        out: dict[str, AliasPrice] = {}
        for m in resp.json().get("data", []):
            info = m.get("model_info") or {}
            name = m.get("model_name")
            out[name] = AliasPrice(name, _as_float(info.get("input_cost_per_token")), _as_float(info.get("output_cost_per_token")))
        return out

    def unpriced(self, aliases: list[str]) -> list[str]:
        """Aliases sem preço conhecido (zero ou ausentes): o gasto deles não seria contabilizado."""
        prices = self.prices()
        return [a for a in aliases if a not in prices or not prices[a].known]

    # --- chaves --------------------------------------------------------------------------------
    def create_key(self, run_id: str, role: str, *, max_budget_usd: float, models: list[str],
                   runs_dir: str = "") -> VirtualKey:
        data = self._post(
            "/key/generate",
            {
                "max_budget": max_budget_usd,
                "models": models,
                "metadata": {"run_id": run_id, "role": role, "owner": KEY_OWNER, "runs_dir": runs_dir},
                "key_alias": f"{KEY_OWNER}-{run_id}-{role}",
            },
        )
        return VirtualKey(key=data["key"], run_id=run_id, role=role, max_budget_usd=max_budget_usd)

    def spend(self, key: str) -> KeySpend:
        resp = self._client.get("/key/info", params={"key": key})
        if resp.status_code >= 400:
            raise GatewayError(f"/key/info -> HTTP {resp.status_code}: {resp.text[:300]}")
        info = resp.json().get("info", {})
        return KeySpend(spend_usd=float(info.get("spend") or 0.0), max_budget_usd=info.get("max_budget"))

    def settled_spend(self, key: str, *, wait_s: float = 20.0, interval_s: float = 2.0, stable_reads: int = 3) -> KeySpend:
        """Gasto depois que o LiteLLM grava o lote no banco (chega com alguns segundos de atraso).

        Para quando o valor se repete: uma vez, se já é positivo; `stable_reads` vezes seguidas, se é zero
        (chave que talvez nunca tenha sido usada). Assim uma chave sem uso não segura o encerramento por `wait_s`.
        """
        last = self.spend(key)
        repeats = 0
        waited = 0.0
        while waited < wait_s:
            time.sleep(interval_s)
            waited += interval_s
            current = self.spend(key)
            repeats = repeats + 1 if current.spend_usd == last.spend_usd else 0
            if repeats and current.spend_usd > 0:
                return current
            if repeats >= stable_reads:
                return current
            last = current
        return last

    def revoke(self, key: str) -> None:
        resp = self._client.post("/key/delete", json={"keys": [key]})
        if resp.status_code >= 400 and resp.status_code != 404:
            raise GatewayError(f"/key/delete -> HTTP {resp.status_code}: {resp.text[:300]}")

    def run_keys(self, run_id: str | None = None, *, runs_dir: str | None = None) -> dict[str, list[tuple[str, str]]]:
        """Chaves da fábrica ainda ativas, como {run_id: [(papel, token)]}.

        Com `runs_dir`, só as chaves de execuções daquela pasta. O LiteLLM devolve o hash da chave
        (token), que serve para revogar pela API.
        """
        out: dict[str, list[tuple[str, str]]] = {}
        page = 1
        while True:
            resp = self._client.get("/key/list", params={"return_full_object": "true", "size": 100, "page": page})
            if resp.status_code >= 400:
                raise GatewayError(f"/key/list -> HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            for k in data.get("keys", []):
                meta = k.get("metadata") or {}
                if (meta.get("owner") == KEY_OWNER and meta.get("run_id")
                        and (run_id is None or meta["run_id"] == run_id)
                        and (runs_dir is None or meta.get("runs_dir") == runs_dir)):
                    out.setdefault(meta["run_id"], []).append((meta.get("role", "?"), k.get("token") or k.get("key_name")))
            if page >= int(data.get("total_pages") or 1):
                return out
            page += 1

    def revoke_run(self, run_id: str) -> int:
        tokens = [t for _, t in self.run_keys(run_id).get(run_id, [])]
        for t in tokens:
            self.revoke(t)
        return len(tokens)


def chat(base_url: str, key: str, model: str, messages: list[dict], *, timeout: float = 120.0, **extra) -> httpx.Response:
    return httpx.post(
        f"{base_url}/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": model, "messages": messages, **extra},
        timeout=timeout,
    )
