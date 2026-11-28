"""Chaves virtuais do LiteLLM: uma por execução, com orçamento e revogável.

A chave real do provedor fica só no LiteLLM. O sandbox recebe a chave virtual.
Não há prazo de validade por tempo: um sandbox em pausa não pode perder a credencial.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx


class GatewayError(RuntimeError):
    pass


@dataclass(frozen=True)
class VirtualKey:
    key: str
    run_id: str
    max_budget_usd: float


@dataclass(frozen=True)
class KeySpend:
    spend_usd: float
    max_budget_usd: float | None


class Gateway:
    def __init__(self, base_url: str, master_key: str, *, timeout: float = 30.0) -> None:
        self._client = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {master_key}"},
            timeout=timeout,
        )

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

    def create_key(self, run_id: str, *, max_budget_usd: float, models: list[str]) -> VirtualKey:
        data = self._post(
            "/key/generate",
            {
                "max_budget": max_budget_usd,
                "models": models,
                "metadata": {"run_id": run_id, "owner": "orcspike"},
                "key_alias": f"orcspike-{run_id}",
            },
        )
        return VirtualKey(key=data["key"], run_id=run_id, max_budget_usd=max_budget_usd)

    def spend(self, key: str) -> KeySpend:
        resp = self._client.get("/key/info", params={"key": key})
        if resp.status_code >= 400:
            raise GatewayError(f"/key/info -> HTTP {resp.status_code}: {resp.text[:300]}")
        info = resp.json().get("info", {})
        return KeySpend(spend_usd=float(info.get("spend") or 0.0), max_budget_usd=info.get("max_budget"))

    def settled_spend(self, key: str, *, wait_s: float = 20.0, interval_s: float = 2.0) -> KeySpend:
        """Gasto da chave depois que o LiteLLM grava o lote no banco (chega com alguns segundos de atraso)."""
        import time

        last = self.spend(key)
        waited = 0.0
        while waited < wait_s:
            time.sleep(interval_s)
            waited += interval_s
            current = self.spend(key)
            if current.spend_usd == last.spend_usd and current.spend_usd > 0:
                return current
            last = current
        return last

    def revoke(self, key: str) -> None:
        resp = self._client.post("/key/delete", json={"keys": [key]})
        if resp.status_code >= 400 and resp.status_code != 404:
            raise GatewayError(f"/key/delete -> HTTP {resp.status_code}: {resp.text[:300]}")

    def list_run_keys(self) -> dict[str, str]:
        """Chaves criadas pelo orcspike ainda ativas, como {run_id: token}.

        O LiteLLM devolve o hash da chave (token), que serve para revogar pela API.
        """
        resp = self._client.get("/key/list", params={"return_full_object": "true", "size": 100})
        if resp.status_code >= 400:
            raise GatewayError(f"/key/list -> HTTP {resp.status_code}: {resp.text[:300]}")
        out: dict[str, str] = {}
        for k in resp.json().get("keys", []):
            meta = k.get("metadata") or {}
            if meta.get("owner") == "orcspike" and meta.get("run_id"):
                out[meta["run_id"]] = k.get("token") or k.get("key_name")
        return out


def chat(base_url: str, key: str, model: str, text: str, *, timeout: float = 60.0) -> httpx.Response:
    """Chamada mínima de chat, usada para testar se uma chave é aceita."""
    return httpx.post(
        f"{base_url}/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": model, "messages": [{"role": "user", "content": text}]},
        timeout=timeout,
    )
