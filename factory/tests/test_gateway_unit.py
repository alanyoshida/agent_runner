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
