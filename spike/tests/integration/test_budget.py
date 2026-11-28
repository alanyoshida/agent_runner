"""Q7: o corte por orçamento da chave virtual funciona e o gasto é legível.

O modelo falso custa 0,00001 por token; uma chamada já passa do orçamento mínimo (0,00001).
O resultado é gravado em spike/runs/evidence/q7-budget.json.
"""

import json
import time
import uuid

import pytest

from orcspike.config import RUNS_DIR
from orcspike.gateway import chat

pytestmark = pytest.mark.litellm


def test_budget_cut(gateway, settings):
    run_id = f"test-budget-{uuid.uuid4().hex[:8]}"
    other = gateway.create_key(f"{run_id}-other", max_budget_usd=1.0, models=["mock-model"])
    vk = gateway.create_key(run_id, max_budget_usd=0.00001, models=["mock-model"])
    attempts = []
    try:
        first = chat(settings.litellm_url, vk.key, "mock-model", "ping")
        attempts.append({"call": 1, "status": first.status_code})
        assert first.status_code == 200, first.text

        refused = None
        deadline = time.monotonic() + 90
        n = 1
        while time.monotonic() < deadline:
            time.sleep(3)
            n += 1
            resp = chat(settings.litellm_url, vk.key, "mock-model", "ping")
            attempts.append({"call": n, "status": resp.status_code, "t": round(time.monotonic(), 1)})
            if resp.status_code >= 400:
                refused = resp
                break
        assert refused is not None, "o gateway não cortou a chave depois de estourar o orçamento"
        assert "budget" in refused.text.lower(), refused.text

        # O LiteLLM corta pelo cache em memória e grava o gasto no banco em lote,
        # então o valor legível por /key/info aparece com atraso.
        spend = gateway.spend(vk.key)
        spend_wait_s = 0
        while spend.spend_usd <= spend.max_budget_usd and spend_wait_s < 90:
            time.sleep(3)
            spend_wait_s += 3
            spend = gateway.spend(vk.key)
        assert spend.spend_usd > spend.max_budget_usd

        unaffected = chat(settings.litellm_url, other.key, "mock-model", "ping")
        assert unaffected.status_code == 200, unaffected.text

        evidence = {
            "question": "Q7",
            "max_budget_usd": vk.max_budget_usd,
            "spend_usd_after": spend.spend_usd,
            "spend_visible_after_s": spend_wait_s,
            "calls_until_refused": n,
            "attempts": attempts,
            "refusal_status": refused.status_code,
            "refusal_excerpt": refused.text[:300],
            "other_key_status": unaffected.status_code,
        }
        out = RUNS_DIR / "evidence"
        out.mkdir(parents=True, exist_ok=True)
        (out / "q7-budget.json").write_text(json.dumps(evidence, indent=2, ensure_ascii=False))
    finally:
        gateway.revoke(vk.key)
        gateway.revoke(other.key)
