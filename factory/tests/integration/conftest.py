"""Fixtures de integração: gateway da fábrica no ar (factory gateway up) e imagem do agente."""

import subprocess

import pytest

from factory.config import AGENT_IMAGE, ConfigError, Settings
from factory.gateway import Gateway


@pytest.fixture(scope="session")
def settings(tmp_path_factory):
    try:
        s = Settings.load()
    except ConfigError as exc:
        pytest.skip(f"gateway da fábrica não configurado: {exc}")
    from dataclasses import replace

    return replace(s, runs_dir=tmp_path_factory.mktemp("runs"), model_mode="mock-model")


@pytest.fixture(scope="session")
def gateway(settings):
    gw = Gateway(settings.litellm_url, settings.litellm_master_key)
    if not gw.healthy():
        pytest.skip("gateway da fábrica fora do ar: rode `factory gateway up`")
    yield gw
    gw.close()


@pytest.fixture(scope="session")
def agent_image():
    if subprocess.run(["docker", "image", "inspect", AGENT_IMAGE], capture_output=True).returncode != 0:
        pytest.skip(f"imagem {AGENT_IMAGE} ausente: construa com docker build (README)")
    return AGENT_IMAGE
