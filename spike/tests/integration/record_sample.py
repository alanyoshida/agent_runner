"""Grava um fluxo real de eventos (tarefa 5.1) em tests/fixtures/events-sample.jsonl.

Gasta tokens do modelo real. Uso: uv run --project spike python spike/tests/integration/record_sample.py
"""

import json
import uuid
from pathlib import Path

from orcspike import sandbox as sbx
from orcspike.config import MODEL_ALIAS, RUNS_DIR, Settings
from orcspike.gateway import Gateway
from orcspike.session import CheckResult, HttpOpenCodeAPI, SessionDriver

OUT = Path(__file__).resolve().parents[1] / "fixtures" / "events-sample.jsonl"
PROMPT = "Liste os arquivos do diretório atual e rode `python -m pytest -q`. Responda em uma frase quantos testes passaram."


def main() -> None:
    settings = Settings.load()
    gw = Gateway(settings.litellm_url, settings.litellm_master_key)
    sb = sbx.provision(f"sample-{uuid.uuid4().hex[:6]}", settings, gw, model=MODEL_ALIAS, runs_dir=RUNS_DIR, budget_usd=0.5)
    api = HttpOpenCodeAPI(sb.base_url, sb.auth)
    try:
        d = SessionDriver(api, sb.run_dir / "events.jsonl")
        sid = d.create_session("sample")
        result = d.run_step("sample", sid, prompt=PROMPT, check=lambda: CheckResult(True, "amostra"), timeout_active_s=300)
        print(json.dumps(result.to_dict(), indent=1, ensure_ascii=False)[:1500])
        events = [json.loads(line)["event"] for line in (sb.run_dir / "events.jsonl").read_text().splitlines()]
        OUT.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
        print(f"{len(events)} eventos gravados em {OUT}")
        print("custo:", gw.settled_spend(sb.key.key).spend_usd)
    finally:
        api.close()
        sbx.remove(sb, gw)
        gw.close()


if __name__ == "__main__":
    main()
