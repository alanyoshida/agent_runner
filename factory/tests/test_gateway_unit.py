"""Preço por alias lido de /model/info (resposta simulada)."""

import httpx

from factory.gateway import Gateway


def fake_model_info(request):
    return httpx.Response(200, json={"data": [
        {"model_name": "factory-dev", "model_info": {"input_cost_per_token": "1.5e-07", "output_cost_per_token": 6e-07}},
        {"model_name": "factory-review", "model_info": {"input_cost_per_token": 0, "output_cost_per_token": 0}},
        {"model_name": "factory-product", "model_info": {"input_cost_per_token": None}},
    ]})


def test_zero_or_missing_price_is_unpriced():
    gw = Gateway("http://gw", "sk", transport=httpx.MockTransport(fake_model_info))
    assert gw.unpriced(["factory-dev", "factory-review", "factory-product", "x"]) == ["factory-review", "factory-product", "x"]


def test_settled_spend_stops_early_for_unused_key(monkeypatch):
    import factory.gateway as g

    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"info": {"spend": 0.0, "max_budget": 1}})

    gw = Gateway("http://gw", "sk", transport=httpx.MockTransport(handler))
    assert gw.settled_spend("k", wait_s=20, interval_s=2).spend_usd == 0.0
    assert len(calls) == 4  # leitura inicial + 3 repetidas (não as 10 do prazo inteiro)


def test_settled_spend_waits_for_delayed_write(monkeypatch):
    import factory.gateway as g

    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    values = iter([0.0, 0.0, 0.5, 0.5])

    def handler(request):
        return httpx.Response(200, json={"info": {"spend": next(values), "max_budget": 1}})

    gw = Gateway("http://gw", "sk", transport=httpx.MockTransport(handler))
    assert gw.settled_spend("k").spend_usd == 0.5


def test_httpx_info_logs_are_silenced():
    import logging

    import factory.gateway  # noqa: F401

    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
