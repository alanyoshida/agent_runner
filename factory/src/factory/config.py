"""Configuração da fábrica.

Dois arquivos, nunca versionados:
- `factory/.env`: configuração do provedor e da frente (preenchida por você a partir de `.env.example`);
- `factory/.secrets.env`: segredos gerados localmente (chave mestra do gateway, senhas dos bancos e
  chave das sessões do servidor), criados por `factory gateway init` e `factory serve init` e nunca
  sobrescritos: cada comando só acrescenta o que falta.

O servidor do grafo lê o necessário destes arquivos; a chave do provedor não entra no processo do grafo.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit

FACTORY_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = FACTORY_DIR.parent
ENV_FILE = FACTORY_DIR / ".env"
ENV_EXAMPLE = FACTORY_DIR / ".env.example"
SECRETS_FILE = FACTORY_DIR / ".secrets.env"
DOCKER_DIR = FACTORY_DIR / "docker"
FIXTURES_DIR = FACTORY_DIR / "fixtures"
DEFAULT_RUNS_DIR = FACTORY_DIR / "runs"
REPOS_FILE = FACTORY_DIR / "repos.toml"
PANEL_DIR = FACTORY_DIR / "panel"
PANEL_DIST = PANEL_DIR / "dist"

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


GATEWAY_SECRETS = {
    "LITELLM_MASTER_KEY": lambda: f"sk-{secrets.token_urlsafe(32)}",
    "LITELLM_DB_PASSWORD": lambda: secrets.token_urlsafe(24),
}
SERVER_SECRETS = {
    "FACTORY_DB_PASSWORD": lambda: secrets.token_urlsafe(24),
    "FACTORY_SESSION_KEY": lambda: secrets.token_urlsafe(48),
}
_SECRETS_HEADER = ("# Segredos gerados por `factory gateway init` e `factory serve init`. Não edite nem recrie: "
                   "os bancos guardam a senha da primeira vez.\n")


def ensure_secrets(path: Path, wanted: dict[str, Callable[[], str]]) -> list[str]:
    """Acrescenta ao arquivo de segredos os valores de `wanted` que faltam. Nunca altera um valor presente.

    Devolve os nomes acrescentados. O arquivo é criado com permissão 600 quando não existe.
    """
    missing = [k for k in wanted if not read_env_file(path).get(k)]
    if not missing:
        return []
    lines = "".join(f"{k}={wanted[k]()}\n" for k in missing)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(_SECRETS_HEADER + lines)
        return missing
    current = path.read_text(encoding="utf-8")
    with path.open("a", encoding="utf-8") as fh:
        fh.write(("" if current.endswith("\n") or not current else "\n") + lines)
    os.chmod(path, 0o600)
    return missing


def init_secrets(path: Path = SECRETS_FILE) -> bool:
    """Gera os segredos do gateway que faltam. Devolve False se nada mudou."""
    return bool(ensure_secrets(path, GATEWAY_SECRETS))


def init_server_secrets(path: Path = SECRETS_FILE) -> list[str]:
    """Gera os segredos do servidor de execuções que faltam (senha do banco e chave das sessões)."""
    return ensure_secrets(path, SERVER_SECRETS)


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
    # Redes do Docker que a saída controlada dos fluxos também alcança, fora das exclusões (laboratório e
    # testes). Vazio por padrão: um Run só alcança o CIDR dele pela rede da máquina.
    flow_lab_networks: tuple[str, ...] = ()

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
            flow_lab_networks=tuple(n.strip() for n in get("FACTORY_FLOW_LAB_NETWORKS", "").split(",") if n.strip()),
        )


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


@dataclass(frozen=True)
class ServerSettings:
    """Configuração do servidor de execuções (`factory serve`).

    Carregar não valida: quem decide se dá para subir é `factory.server.startup.check_settings`, que
    aponta cada problema pelo nome da variável.
    """

    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_role: str = "factory-operator"
    public_url: str = "http://127.0.0.1:4420"
    host: str = "127.0.0.1"
    port: int = 4420
    database_url: str = ""
    session_key: str = ""
    max_active_fronts: int = 4
    session_ttl_s: int = 8 * 3600
    event_retention_days: int = 30
    repos_file: Path = REPOS_FILE
    panel_dist: Path = PANEL_DIST

    @property
    def public_https(self) -> bool:
        return urlsplit(self.public_url).scheme == "https"

    @property
    def public_is_loopback(self) -> bool:
        return (urlsplit(self.public_url).hostname or "") in LOOPBACK_HOSTS

    @classmethod
    def load(cls, env_file: Path = ENV_FILE, secrets_file: Path = SECRETS_FILE) -> "ServerSettings":
        values = {**read_env_file(env_file), **read_env_file(secrets_file)}

        def get(key: str, default: str = "") -> str:
            return (os.environ.get(key) or values.get(key) or default).strip()

        database_url = get("FACTORY_DATABASE_URL")
        password = values.get("FACTORY_DB_PASSWORD", "")
        if not database_url and password:
            database_url = (f"postgresql://factory:{quote(password, safe='')}@127.0.0.1:"
                            f"{get('FACTORY_DB_HOST_PORT', '4421')}/factory")
        port = int(get("FACTORY_SERVER_PORT", "4420"))
        return cls(
            oidc_issuer=get("FACTORY_OIDC_ISSUER").rstrip("/"),
            oidc_client_id=get("FACTORY_OIDC_CLIENT_ID"),
            oidc_client_secret=get("FACTORY_OIDC_CLIENT_SECRET"),
            oidc_role=get("FACTORY_OIDC_ROLE", "factory-operator"),
            public_url=get("FACTORY_PUBLIC_URL", f"http://127.0.0.1:{port}").rstrip("/"),
            host=get("FACTORY_SERVER_HOST", "127.0.0.1"),
            port=port,
            database_url=database_url,
            session_key=values.get("FACTORY_SESSION_KEY", ""),
            max_active_fronts=int(get("FACTORY_MAX_ACTIVE_FRONTS", "4")),
            session_ttl_s=int(get("FACTORY_SESSION_TTL_S", str(8 * 3600))),
            event_retention_days=int(get("FACTORY_EVENT_RETENTION_DAYS", "30")),
            repos_file=Path(get("FACTORY_REPOS_FILE", str(REPOS_FILE))),
            panel_dist=Path(get("FACTORY_PANEL_DIST", str(PANEL_DIST))),
        )
