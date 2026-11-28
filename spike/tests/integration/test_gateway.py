import uuid

import pytest

from orcspike.gateway import chat

pytestmark = pytest.mark.litellm


def test_virtual_key_works_then_is_refused_after_revoke(gateway, settings):
    run_id = f"test-{uuid.uuid4().hex[:8]}"
    vk = gateway.create_key(run_id, max_budget_usd=1.0, models=["mock-model"])
    try:
        ok = chat(settings.litellm_url, vk.key, "mock-model", "ping")
        assert ok.status_code == 200, ok.text
        assert ok.json()["choices"][0]["message"]["content"] == "pong"
        assert gateway.list_run_keys().get(run_id)
    finally:
        gateway.revoke(vk.key)

    refused = chat(settings.litellm_url, vk.key, "mock-model", "ping")
    assert refused.status_code in (401, 403), refused.text
    assert run_id not in gateway.list_run_keys()


def test_key_cannot_use_models_outside_its_list(gateway, settings):
    vk = gateway.create_key(f"test-{uuid.uuid4().hex[:8]}", max_budget_usd=1.0, models=["mock-model"])
    try:
        resp = chat(settings.litellm_url, vk.key, "factory-model", "ping")
        assert resp.status_code in (401, 403), resp.text
    finally:
        gateway.revoke(vk.key)
