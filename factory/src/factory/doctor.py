"""`factory doctor`: confere o que uma frente precisa antes de começar."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Callable

from factory import config as cfg
from factory.gateway import Gateway

PRICE_VARS = {
    "factory-dev": "LLM_DEV_INPUT_COST_PER_TOKEN / LLM_DEV_OUTPUT_COST_PER_TOKEN",
    "factory-review": "LLM_REVIEW_INPUT_COST_PER_TOKEN / LLM_REVIEW_OUTPUT_COST_PER_TOKEN",
    "factory-product": "LLM_PRODUCT_INPUT_COST_PER_TOKEN / LLM_PRODUCT_OUTPUT_COST_PER_TOKEN",
}


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def image_exists(image: str = cfg.AGENT_IMAGE) -> bool:
    return subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0


def checks(gateway: Gateway, *, image_check: Callable[[], bool] = image_exists) -> list[Check]:
    out: list[Check] = []
    healthy = gateway.healthy()
    out.append(Check("gateway", healthy, gateway.base_url if healthy else f"sem resposta em {gateway.base_url}: rode `factory gateway up`"))
    if healthy:
        for alias in cfg.ROLE_ALIASES.values():
            missing = alias in gateway.unpriced([alias])
            detail = (
                f"sem preço: preencha LLM_INPUT_COST_PER_TOKEN / LLM_OUTPUT_COST_PER_TOKEN "
                f"(ou {PRICE_VARS[alias]}) em factory/.env e rode `factory gateway restart`"
                if missing else "preço conhecido"
            )
            out.append(Check(f"preço {alias}", not missing, detail))
    has_image = image_check()
    out.append(Check("imagem do agente", has_image, cfg.AGENT_IMAGE if has_image else f"{cfg.AGENT_IMAGE} ausente: veja o README"))
    return out


def run_doctor() -> int:
    try:
        settings = cfg.Settings.load()
    except cfg.ConfigError as exc:
        print(f"[falha] configuração: {exc}")
        return 1
    with Gateway(settings.litellm_url, settings.litellm_master_key) as gw:
        results = checks(gw)
    for c in results:
        print(f"[{'ok' if c.ok else 'falha'}] {c.name}: {c.detail}")
    return 0 if all(c.ok for c in results) else 1
