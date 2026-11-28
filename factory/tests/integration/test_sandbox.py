"""Sandbox real (Docker + gateway da fábrica, mock-model): provisionamento, isolamento, reconexão e limpeza."""

import json
import stat
import subprocess
import sys

import pytest

from factory import sandbox as sbx
from factory.cli import main as cli_main
from factory.config import ENV_FILE, SANDBOX_LABEL, read_env_file

pytestmark = [pytest.mark.docker, pytest.mark.litellm]


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True).stdout


@pytest.fixture
def target(tmp_path):
    repo = tmp_path / "alvo"
    assert cli_main(["toy-repo", str(repo)]) == 0
    return repo


@pytest.fixture
def provisioned(settings, gateway, agent_image):
    created = []

    def make(run_id, repo, **kw):
        sb = sbx.provision(run_id, repo, settings, gateway, **kw)
        created.append(sb)
        return sb

    yield make
    for sb in created:
        sbx.remove(sb, gateway)


def test_provision_keeps_original_and_isolates_provider_key(target, settings, gateway, provisioned):
    status_before, branches_before = git(target, "status", "--porcelain"), git(target, "branch", "-a")
    sb = provisioned("it-prov", target)

    with sb.client() as c:
        names = [x["name"] for x in c.get("/command").json()]
    assert "opsx-propose" in names and "opsx-apply" in names
    assert git(sb.workspace, "status", "--porcelain") == ""  # comandos gerados ficam fora dos commits
    assert git(sb.workspace, "rev-parse", "--abbrev-ref", "HEAD").strip() == "factory/it-prov"
    assert git(target, "status", "--porcelain") == status_before
    assert git(target, "branch", "-a") == branches_before

    assert stat.S_IMODE((sb.run_dir / sbx.SANDBOX_FILE).stat().st_mode) == 0o600
    provider_key = read_env_file(ENV_FILE).get("LLM_PROVIDER_API_KEY", "")
    env = subprocess.run(["docker", "exec", sb.container, "env"], capture_output=True, text=True).stdout
    cfg = subprocess.run(["docker", "exec", sb.container, "cat", "/opt/orcfactory/opencode.json"], capture_output=True, text=True).stdout
    assert sb.info.keys["dev"] in env and sb.info.keys["review"] in env
    assert sb.info.keys["product"] not in env  # a chave do Produto fica só no host
    if provider_key:
        assert provider_key not in env and provider_key not in cfg
    assert not (sb.run_dir / ".sandbox.env").exists()


def test_unpriced_model_fails_before_container_and_keys(target, settings, gateway, agent_image):
    with pytest.raises(sbx.SandboxError, match="sem preço"):
        sbx.provision("it-noprice", target, settings, gateway,
                      aliases={"dev": "alias-sem-preco", "review": "mock-model", "product": "mock-model"})
    assert "it-noprice" not in sbx.list_sandboxes()
    assert "it-noprice" not in gateway.run_keys("it-noprice")


def test_attach_from_new_process_and_lost_sandbox(target, settings, gateway, provisioned):
    sb = provisioned("it-attach", target)
    code = (
        "import sys; from pathlib import Path; from factory.sandbox import attach;"
        f"sb = attach('it-attach', Path({str(settings.runs_dir)!r}));"
        "c = sb.client(); print(c.get('/command').status_code)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.stdout.strip() == "200", out.stderr

    subprocess.run(["docker", "stop", "-t", "1", sb.container], capture_output=True)
    again = sbx.attach("it-attach", settings.runs_dir)  # parado: religa
    with again.client() as c:
        assert c.get("/command").status_code == 200

    subprocess.run(["docker", "rm", "-f", sb.container], capture_output=True)
    with pytest.raises(sbx.SandboxLost, match="perdido"):
        sbx.attach("it-attach", settings.runs_dir)
    assert (sb.workspace / ".git").exists()


def test_cleanup_keeps_paused_front(target, settings, gateway, provisioned):
    paused = provisioned("it-paused", target)
    done = provisioned("it-done", target)
    sbx.mark_final(done.run_dir, {"estado": "pronta para integrar"})

    cleaned = sbx.cleanup(gateway, runs_dir=settings.runs_dir)

    assert "it-done" in cleaned and "it-paused" not in cleaned
    assert sbx.container_state(paused.container) == "running"
    assert sbx.container_state(done.container) is None
    assert "it-paused" in gateway.run_keys("it-paused")
    assert "it-done" not in gateway.run_keys("it-done")


def test_cleanup_ignores_other_runs_dir(target, settings, gateway, provisioned, tmp_path):
    sb = provisioned("it-otherdir", target)
    other = tmp_path / "outra-pasta"
    other.mkdir()
    assert "it-otherdir" not in sbx.cleanup(gateway, runs_dir=other)
    assert sbx.container_state(sb.container) == "running"
    labels = subprocess.run(["docker", "inspect", "-f", "{{json .Config.Labels}}", sb.container], capture_output=True, text=True).stdout
    assert json.loads(labels)[f"{SANDBOX_LABEL}.runs_dir"] == str(settings.runs_dir.resolve())
