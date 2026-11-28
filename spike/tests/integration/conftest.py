import pytest

from orcspike.config import Settings
from orcspike.gateway import Gateway


@pytest.fixture(scope="session")
def settings():
    try:
        return Settings.load()
    except RuntimeError as exc:
        pytest.skip(str(exc))


@pytest.fixture(scope="session")
def gateway(settings):
    gw = Gateway(settings.litellm_url, settings.litellm_master_key)
    if not gw.healthy():
        pytest.skip("LiteLLM fora do ar: rode docker compose up (ver spike/README.md)")
    yield gw
    gw.close()
