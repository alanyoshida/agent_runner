"""Driver contra o servidor OpenCode real (mock-model): envio num processo, acompanhamento noutro."""

import subprocess
import sys

import pytest

from factory import sandbox as sbx
from factory.cli import main as cli_main
from factory.session import CheckResult, HttpOpenCodeAPI, Outcome, SessionDriver

pytestmark = [pytest.mark.docker, pytest.mark.litellm]


@pytest.fixture
def sandbox(tmp_path, settings, gateway, agent_image):
    repo = tmp_path / "alvo"
    assert cli_main(["toy-repo", str(repo)]) == 0
    sb = sbx.provision("it-driver", repo, settings, gateway)
    yield sb
    sbx.remove(sb, gateway)


def test_reconnect_in_new_process_sees_end_of_step(sandbox, settings, tmp_path):
    key = "it-driver:propose:0"
    code = f"""
from pathlib import Path
from factory.sandbox import attach
from factory.session import HttpOpenCodeAPI, SessionDriver
sb = attach("it-driver", Path({str(settings.runs_dir)!r}))
api = HttpOpenCodeAPI(sb.base_url, sb.auth)
d = SessionDriver(api, Path({str(tmp_path / 'a.jsonl')!r}))
sid = d.create_session("frente")
text = d.expand_command("opsx-propose", "item de teste")
d.send(sid, {key!r}, text)
print(sid)
api.close()
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    session_id = out.stdout.strip().splitlines()[-1]

    sb = sbx.attach("it-driver", settings.runs_dir)
    api = HttpOpenCodeAPI(sb.base_url, sb.auth)
    try:
        d = SessionDriver(api, tmp_path / "b.jsonl")
        result = d.follow("propose", session_id, check=lambda: CheckResult(True, "ok"),
                          timeout_active_s=60, expect_send_key=key)
        assert result.outcome is Outcome.COMPLETED
        assert result.counters.last_message == "pong"
        assert d.send(session_id, key, "de novo") is False  # já enviado: não reenvia
        users = [m for m in api.messages(session_id) if m["info"]["role"] == "user"]
        assert len(users) == 1
        assert "item de teste" in "".join(p.get("text", "") for p in users[0]["parts"])
    finally:
        api.close()
