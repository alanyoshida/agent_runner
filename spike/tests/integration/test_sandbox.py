import subprocess
import uuid

import httpx
import pytest

from orcspike import sandbox as sbx
from orcspike.gateway import chat

pytestmark = [pytest.mark.docker, pytest.mark.litellm]


def _rid(prefix="t"):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _opencode_4096_pids():
    out = subprocess.run(["pgrep", "-f", "opencode serve.*--port 4096"], capture_output=True, text=True).stdout
    return sorted(out.split())


def _container_exists(name):
    return subprocess.run(["docker", "inspect", name], capture_output=True).returncode == 0


@pytest.fixture
def make_sandbox(settings, gateway, tmp_path):
    created = []

    def _make(**kw):
        kw.setdefault("model", "mock-model")
        sb = sbx.provision(_rid(), settings, gateway, runs_dir=tmp_path, **kw)
        created.append(sb)
        return sb

    yield _make
    for sb in created:
        sbx.remove(sb, gateway)


def test_provisioned_sandbox_responds_and_is_local_only(make_sandbox):
    before = _opencode_4096_pids()
    sb = make_sandbox()

    with sb.client() as c:
        names = [cmd["name"] for cmd in c.get("/command").json()]
    assert "opsx-propose" in names and "opsx-apply" in names
    assert httpx.get(f"{sb.base_url}/command").status_code == 401  # sem senha
    assert not sb.base_url.endswith(":4096")
    # O processo do próprio sandbox também aparece no host; o que importa é os anteriores seguirem vivos.
    assert set(before) <= set(_opencode_4096_pids())

    ports = subprocess.run(["docker", "port", sb.container], capture_output=True, text=True).stdout
    assert ports.strip().endswith(sb.base_url.split("//")[1]) and "0.0.0.0" not in ports

    git = sb.exec("git", "log", "--oneline")
    assert git.returncode == 0 and len(git.stdout.splitlines()) == 1
    status = sb.exec("openspec", "list", "--json")
    assert '"root"' in status.stdout and '"root": null' not in status.stdout


def test_ready_failure_cleans_up(settings, gateway, tmp_path):
    run_id = _rid("fail")
    with pytest.raises(sbx.SandboxError) as err:
        sbx.provision(
            run_id, settings, gateway, model="mock-model", runs_dir=tmp_path,
            entrypoint=["sh", "-c", "echo entrada-invalida-boom; exit 3"], ready_timeout_s=20,
        )
    assert "entrada-invalida-boom" in str(err.value)
    assert not _container_exists(f"orcspike-{run_id}")
    assert run_id not in gateway.list_run_keys()
    assert not sbx.is_run_active(tmp_path / run_id)


def test_remove_revokes_key_and_keeps_workspace(settings, gateway, make_sandbox):
    sb = make_sandbox()
    assert chat(settings.litellm_url, sb.key.key, "mock-model", "ping").status_code == 200
    sbx.remove(sb, gateway)
    assert not _container_exists(sb.container)
    assert chat(settings.litellm_url, sb.key.key, "mock-model", "ping").status_code in (401, 403)
    assert (sb.workspace / "todo" / "cli.py").exists()
    assert (sb.workspace / ".git").exists()


def test_cleanup_removes_only_orphans(settings, gateway, make_sandbox, tmp_path):
    orphan = make_sandbox()
    active = make_sandbox()
    sbx.mark_inactive(orphan.run_dir)  # a execução do órfão terminou sem remover o sandbox

    cleaned = sbx.cleanup_orphans(gateway, runs_dir=tmp_path)

    assert orphan.run_id in cleaned and active.run_id not in cleaned
    assert not _container_exists(orphan.container)
    assert orphan.run_id not in gateway.list_run_keys()
    assert chat(settings.litellm_url, orphan.key.key, "mock-model", "ping").status_code in (401, 403)
    assert _container_exists(active.container)
    assert chat(settings.litellm_url, active.key.key, "mock-model", "ping").status_code == 200
