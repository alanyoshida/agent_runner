"""Gateway real (LiteLLM da fábrica), com o mock-model: preço por alias e chaves por papel."""

import pytest

from factory.config import ROLE_ALIASES
from factory.gateway import chat

pytestmark = pytest.mark.litellm


def test_role_aliases_have_price(gateway):
    prices = gateway.prices()
    for alias in [*ROLE_ALIASES.values(), "mock-model"]:
        assert alias in prices
    assert gateway.unpriced(list(ROLE_ALIASES.values())) == []


def test_unknown_alias_is_unpriced(gateway):
    assert gateway.unpriced(["factory-dev", "alias-que-nao-existe"]) == ["alias-que-nao-existe"]


def test_run_keys_listed_and_revoked_together(gateway, settings):
    run_id = "itest-keys"
    gateway.revoke_run(run_id)
    keys = [gateway.create_key(run_id, role, max_budget_usd=0.01, models=["mock-model"]) for role in ("dev", "review", "product")]
    try:
        listed = gateway.run_keys(run_id)[run_id]
        assert sorted(r for r, _ in listed) == ["dev", "product", "review"]
        assert chat(settings.litellm_url, keys[0].key, "mock-model", [{"role": "user", "content": "oi"}]).status_code == 200
        assert gateway.revoke_run(run_id) == 3
        assert run_id not in gateway.run_keys(run_id)
        assert chat(settings.litellm_url, keys[0].key, "mock-model", [{"role": "user", "content": "oi"}]).status_code in (400, 401)
    finally:
        gateway.revoke_run(run_id)
