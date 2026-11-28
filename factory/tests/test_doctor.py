import httpx

from factory.doctor import checks
from factory.gateway import Gateway


def gateway_with(prices):
    def handler(request):
        if request.url.path == "/health/liveliness":
            return httpx.Response(200, json="ok")
        return httpx.Response(200, json={"data": [
            {"model_name": k, "model_info": {"input_cost_per_token": v, "output_cost_per_token": v}} for k, v in prices.items()
        ]})

    return Gateway("http://gw", "sk", transport=httpx.MockTransport(handler))


def test_doctor_points_unpriced_alias_and_variables():
    gw = gateway_with({"factory-dev": 1e-7, "factory-review": 0, "factory-product": 1e-7})
    results = {c.name: c for c in checks(gw, image_check=lambda: True)}
    assert results["preço factory-dev"].ok
    bad = results["preço factory-review"]
    assert not bad.ok
    assert "LLM_REVIEW_INPUT_COST_PER_TOKEN" in bad.detail and "gateway restart" in bad.detail


def test_doctor_reports_missing_image_and_down_gateway():
    gw = Gateway("http://gw", "sk", transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    results = {c.name: c for c in checks(gw, image_check=lambda: False)}
    assert not results["gateway"].ok and "gateway up" in results["gateway"].detail
    assert not results["imagem do agente"].ok
