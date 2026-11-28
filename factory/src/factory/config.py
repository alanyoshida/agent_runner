"""Configuração da fábrica.

Dois arquivos, nunca versionados:
- `factory/.env`: configuração do provedor e da frente (preenchida por você a partir de `.env.example`);
- `factory/.secrets.env`: segredos gerados localmente (chave mestra do gateway e senha do banco),
  criados por `factory gateway init` e nunca sobrescritos.

O servidor do grafo lê o necessário destes arquivos; a chave do provedor não entra no processo do grafo.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

FACTORY_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = FACTORY_DIR.parent
ENV_FILE = FACTORY_DIR / ".env"
ENV_EXAMPLE = FACTORY_DIR / ".env.example"
SECRETS_FILE = FACTORY_DIR / ".secrets.env"
DOCKER_DIR = FACTORY_DIR / "docker"
FIXTURES_DIR = FACTORY_DIR / "fixtures"
DEFAULT_RUNS_DIR = FACTORY_DIR / "runs"

COMPOSE_PROJECT = "orcfactory"
SANDBOX_NETWORK = "orcfactory-net"
LITELLM_INTERNAL_URL = "http://litellm:4000"
AGENT_IMAGE = "orcfactory-agent:0.1"
SANDBOX_LABEL = "orcfactory.run"
KEY_OWNER = "orcfactory"

ROLES = ("dev", "review", "product")
ROLE_ALIASES = {"dev": "factory-dev", "review": "factory-review", "product": "factory-product"}
MOCK_MODEL = "mock-model"
# Provedor do opencode.json do sandbox usado por cada papel que roda lá dentro.
SANDBOX_PROVIDERS = {"dev": "litellm-dev", "review": "litellm-review"}


class ConfigError(RuntimeError):
    pass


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


def init_secrets(path: Path = SECRETS_FILE) -> bool:
    """Cria o arquivo de segredos com valores aleatórios. Devolve False se ele já existia (nada muda)."""
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "# Segredos gerados por `factory gateway init`. Não edite nem recrie: o banco guarda a senha da primeira vez.\n"
        f"LITELLM_MASTER_KEY=sk-{secrets.token_urlsafe(32)}\n"
        f"LITELLM_DB_PASSWORD={secrets.token_urlsafe(24)}\n"
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    return True


@dataclass(frozen=True)
class Settings:
    litellm_master_key: str
    litellm_url: str
    budgets_usd: dict[str, float] = field(default_factory=lambda: {"dev": 3.0, "review": 1.0, "product": 0.5})
    propose_timeout_s: float = 900
    apply_timeout_s: float = 1800
    review_timeout_s: float = 900
    max_resumes: int = 2
    ready_timeout_s: float = 90
    model_mode: str = "role"
    runs_dir: Path = DEFAULT_RUNS_DIR
    product_max_tokens: int = 8000
    product_reasoning: str = "low"
    product_timeout_s: float = 180

    def alias(self, role: str) -> str:
        """Alias do gateway usado por um papel (o mock-model, no modo de teste do encanamento)."""
        return MOCK_MODEL if self.model_mode == MOCK_MODEL else ROLE_ALIASES[role]

    @classmethod
    def load(cls, env_file: Path = ENV_FILE, secrets_file: Path = SECRETS_FILE) -> "Settings":
        values = {**read_env_file(env_file), **read_env_file(secrets_file)}

        def get(key: str, default: str) -> str:
            return os.environ.get(key) or values.get(key) or default

        master = values.get("LITELLM_MASTER_KEY", "")
        if not master:
            raise ConfigError(f"LITELLM_MASTER_KEY ausente: rode `factory gateway init` para gerar {secrets_file.name}")
        return cls(
            litellm_master_key=master,
            litellm_url=f"http://127.0.0.1:{get('LITELLM_HOST_PORT', '4410')}",
            budgets_usd={
                "dev": float(get("FACTORY_BUDGET_DEV_USD", "3")),
                "review": float(get("FACTORY_BUDGET_REVIEW_USD", "1")),
                "product": float(get("FACTORY_BUDGET_PRODUCT_USD", "0.5")),
            },
            propose_timeout_s=float(get("FACTORY_PROPOSE_TIMEOUT_S", "900")),
            apply_timeout_s=float(get("FACTORY_APPLY_TIMEOUT_S", "1800")),
            review_timeout_s=float(get("FACTORY_REVIEW_TIMEOUT_S", "900")),
            max_resumes=int(get("FACTORY_MAX_RESUMES", "2")),
            ready_timeout_s=float(get("FACTORY_READY_TIMEOUT_S", "90")),
            model_mode=get("FACTORY_MODEL_MODE", "role"),
            runs_dir=Path(get("FACTORY_RUNS_DIR", str(DEFAULT_RUNS_DIR))),
            product_max_tokens=int(get("FACTORY_PRODUCT_MAX_TOKENS", "8000")),
            product_reasoning=values.get("FACTORY_PRODUCT_REASONING", os.environ.get("FACTORY_PRODUCT_REASONING", "low")).strip(),
            product_timeout_s=float(get("FACTORY_PRODUCT_TIMEOUT_S", "180")),
        )
