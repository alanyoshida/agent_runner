"""Configuração do spike, lida de spike/.env e sobreposta pelo ambiente do processo."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SPIKE_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = SPIKE_DIR.parent
DEFAULT_ENV_FILE = SPIKE_DIR / ".env"
RUNS_DIR = SPIKE_DIR / "runs"
FIXTURES_DIR = SPIKE_DIR / "fixtures"

# Alias do modelo real no LiteLLM (ver spike/docker/litellm.config.yaml).
MODEL_ALIAS = "factory-model"
# Rede Docker compartilhada entre o LiteLLM e os sandboxes (ver compose.yaml).
SANDBOX_NETWORK = "orcspike-net"
# Endereço do LiteLLM visto de dentro da rede dos sandboxes.
LITELLM_INTERNAL_URL = "http://litellm:4000"
# Imagem do sandbox (ver spike/docker/Dockerfile.agent).
AGENT_IMAGE = "orcspike-agent:0.1"


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


@dataclass(frozen=True)
class Settings:
    litellm_master_key: str
    litellm_url: str
    run_budget_usd: float
    propose_timeout_s: float
    apply_timeout_s: float
    max_resumes: int
    ready_timeout_s: float
    provider_model: str

    @classmethod
    def load(cls, env_file: Path | None = None) -> "Settings":
        values = read_env_file(env_file or DEFAULT_ENV_FILE)
        values.update({k: v for k, v in os.environ.items() if k.startswith(("LITELLM_", "ORCSPIKE_", "LLM_"))})

        def get(key: str, default: str = "") -> str:
            return values.get(key, "") or default

        master = get("LITELLM_MASTER_KEY")
        if not master:
            raise RuntimeError("LITELLM_MASTER_KEY não definido em spike/.env")
        return cls(
            litellm_master_key=master,
            litellm_url=f"http://127.0.0.1:{get('LITELLM_HOST_PORT', '4400')}",
            run_budget_usd=float(get("ORCSPIKE_RUN_BUDGET_USD", "3")),
            propose_timeout_s=float(get("ORCSPIKE_PROPOSE_TIMEOUT_S", "900")),
            apply_timeout_s=float(get("ORCSPIKE_APPLY_TIMEOUT_S", "1800")),
            max_resumes=int(get("ORCSPIKE_MAX_RESUMES", "2")),
            ready_timeout_s=float(get("ORCSPIKE_READY_TIMEOUT_S", "90")),
            provider_model=get("LLM_PROVIDER_MODEL"),
        )
