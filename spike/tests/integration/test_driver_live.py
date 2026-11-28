"""Driver contra um sandbox real com o modelo falso (sem gastar tokens). Evidência de Q1."""

import json
import uuid

import pytest

from orcspike import sandbox as sbx
from orcspike.config import RUNS_DIR
from orcspike.session import CheckResult, HttpOpenCodeAPI, Outcome, SessionDriver, UnknownCommandError

pytestmark = [pytest.mark.docker, pytest.mark.litellm]


def test_openspec_command_dispatch_with_mock_model(settings, gateway, tmp_path):
    sb = sbx.provision(f"drv-{uuid.uuid4().hex[:8]}", settings, gateway, model="mock-model", runs_dir=tmp_path)
    api = HttpOpenCodeAPI(sb.base_url, sb.auth)
    try:
        d = SessionDriver(api, sb.run_dir / "events.jsonl")
        commands = api.commands()
        sid = d.create_session("q1")

        with pytest.raises(UnknownCommandError):
            d.send_command(sid, "nao-existe", "x")

        result = d.run_step(
            "propose", sid, command="opsx-propose", arguments="Adicionar comando done",
            check=lambda: CheckResult(True, "sonda"), timeout_active_s=60,
        )
        assert result.outcome is Outcome.COMPLETED, result.to_dict()
        assert result.last_message == "pong"

        events = [json.loads(line)["event"] for line in (sb.run_dir / "events.jsonl").read_text().splitlines()]
        types = [e["type"] for e in events]
        assert types[-1] == "session.idle"
        user_text = next(
            e["properties"]["part"]["text"] for e in events
            if e["type"] == "message.part.updated" and e["properties"]["part"].get("type") == "text"
        )
        assert "Propose a new change" in user_text and "Adicionar comando done" in user_text

        out = RUNS_DIR / "evidence"
        out.mkdir(parents=True, exist_ok=True)
        (out / "q1-commands.json").write_text(json.dumps({
            "question": "Q1",
            "commands_listed": commands,
            "openspec_commands": [c for c in commands if c.startswith(("opsx-", "openspec-"))],
            "dispatch": "POST /session/{id}/command (síncrono; responde ao fim da execução)",
            "dispatch_result": result.outcome.value,
            "expanded_prompt_starts_with": user_text[:120],
            "arguments_included": "Adicionar comando done" in user_text,
            "unknown_command": "recusado antes do envio pelo driver; o servidor responde HTTP 500 + session.error",
            "event_types": sorted(set(types)),
        }, indent=2, ensure_ascii=False))
    finally:
        api.close()
        sbx.remove(sb, gateway)
