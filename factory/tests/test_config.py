"""Segredos locais separados da configuração do provedor (spec gateway-setup)."""

import stat
import subprocess

import pytest

from factory import config as cfg
from factory.cli import compose_command, main


def test_first_init_creates_owner_only_file(tmp_path):
    path = tmp_path / ".secrets.env"
    assert cfg.init_secrets(path) is True
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600
    values = cfg.read_env_file(path)
    assert values["LITELLM_MASTER_KEY"].startswith("sk-") and len(values["LITELLM_MASTER_KEY"]) > 30
    assert len(values["LITELLM_DB_PASSWORD"]) > 20


def test_repeated_init_keeps_values(tmp_path):
    path = tmp_path / ".secrets.env"
    cfg.init_secrets(path)
    before = path.read_text()
    assert cfg.init_secrets(path) is False
    assert path.read_text() == before


def test_server_init_creates_owner_only_file(tmp_path):
    path = tmp_path / ".secrets.env"
    assert cfg.init_server_secrets(path) == ["FACTORY_DB_PASSWORD", "FACTORY_SESSION_KEY"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    values = cfg.read_env_file(path)
    assert len(values["FACTORY_DB_PASSWORD"]) > 20 and len(values["FACTORY_SESSION_KEY"]) > 40


def test_server_init_adds_to_gateway_secrets_without_changing_them(tmp_path):
    path = tmp_path / ".secrets.env"
    cfg.init_secrets(path)
    before = cfg.read_env_file(path)
    assert cfg.init_server_secrets(path) == ["FACTORY_DB_PASSWORD", "FACTORY_SESSION_KEY"]
    after = cfg.read_env_file(path)
    assert {k: after[k] for k in before} == before
    assert set(after) == set(before) | {"FACTORY_DB_PASSWORD", "FACTORY_SESSION_KEY"}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_server_init_twice_changes_nothing(tmp_path):
    path = tmp_path / ".secrets.env"
    cfg.init_server_secrets(path)
    before = path.read_text()
    assert cfg.init_server_secrets(path) == []
    assert path.read_text() == before


def test_serve_init_command_adds_only_what_is_missing(tmp_path, monkeypatch, capsys):
    """O comando `factory serve init`, e não só a função: a instalação com o gateway pronto e a repetição."""
    path = tmp_path / ".secrets.env"
    monkeypatch.setattr(cfg, "SECRETS_FILE", path)
    monkeypatch.setattr(cfg, "REPOS_FILE", tmp_path / "repos.toml")
    cfg.init_secrets(path)
    gateway = cfg.read_env_file(path)

    assert main(["serve", "init"]) == 0
    first = capsys.readouterr().out
    assert "FACTORY_DB_PASSWORD" in first and "FACTORY_SESSION_KEY" in first and "repos.toml" in first
    after = cfg.read_env_file(path)
    assert {k: after[k] for k in gateway} == gateway and set(after) == set(gateway) | set(cfg.SERVER_SECRETS)
    assert all(after[k] not in first for k in after)  # os valores não vão para a saída

    before = path.read_text()
    assert main(["serve", "init"]) == 0
    assert path.read_text() == before and "FACTORY_SESSION_KEY" not in capsys.readouterr().out


def test_gateway_init_after_server_init_adds_gateway_secrets(tmp_path):
    path = tmp_path / ".secrets.env"
    cfg.init_server_secrets(path)
    before = cfg.read_env_file(path)
    assert cfg.init_secrets(path) is True
    after = cfg.read_env_file(path)
    assert after["LITELLM_MASTER_KEY"].startswith("sk-") and {k: after[k] for k in before} == before


def test_server_settings_defaults(tmp_path):
    s = cfg.ServerSettings.load(tmp_path / ".env", tmp_path / ".secrets.env")
    assert (s.oidc_issuer, s.oidc_client_id, s.oidc_client_secret) == ("", "", "")
    assert s.oidc_role == "factory-operator"
    assert (s.host, s.port, s.public_url) == ("127.0.0.1", 4420, "http://127.0.0.1:4420")
    assert (s.max_active_fronts, s.session_ttl_s, s.event_retention_days) == (4, 28800, 30)
    assert s.database_url == "" and s.repos_file == cfg.REPOS_FILE


def test_server_settings_from_files(tmp_path):
    secrets_file, env_file = tmp_path / ".secrets.env", tmp_path / ".env"
    cfg.init_server_secrets(secrets_file)
    env_file.write_text(
        "FACTORY_OIDC_ISSUER=https://id.exemplo/realms/time/\nFACTORY_OIDC_CLIENT_ID=factory\n"
        "FACTORY_OIDC_CLIENT_SECRET=s3\nFACTORY_OIDC_ROLE=operador\nFACTORY_PUBLIC_URL=https://fabrica.exemplo/\n"
        "FACTORY_SERVER_PORT=4999\nFACTORY_DB_HOST_PORT=5999\nFACTORY_MAX_ACTIVE_FRONTS=2\n"
        "FACTORY_SESSION_TTL_S=600\nFACTORY_EVENT_RETENTION_DAYS=7\n")
    s = cfg.ServerSettings.load(env_file, secrets_file)
    assert s.oidc_issuer == "https://id.exemplo/realms/time" and s.oidc_role == "operador"
    assert s.public_url == "https://fabrica.exemplo" and s.public_https and not s.public_is_loopback
    assert (s.port, s.max_active_fronts, s.session_ttl_s, s.event_retention_days) == (4999, 2, 600, 7)
    assert s.database_url.startswith("postgresql://factory:") and s.database_url.endswith("@127.0.0.1:5999/factory")
    assert s.session_key == cfg.read_env_file(secrets_file)["FACTORY_SESSION_KEY"]


def test_env_example_lists_server_variables():
    example = cfg.read_env_file(cfg.ENV_EXAMPLE)
    for name in ("FACTORY_OIDC_ISSUER", "FACTORY_OIDC_CLIENT_ID", "FACTORY_OIDC_CLIENT_SECRET", "FACTORY_OIDC_ROLE",
                 "FACTORY_PUBLIC_URL", "FACTORY_SERVER_PORT", "FACTORY_MAX_ACTIVE_FRONTS", "FACTORY_SESSION_TTL_S",
                 "FACTORY_EVENT_RETENTION_DAYS"):
        assert name in example, name
    assert example["FACTORY_OIDC_CLIENT_SECRET"] == ""


def test_recreating_provider_env_does_not_touch_secrets(tmp_path):
    secrets_file, env_file = tmp_path / ".secrets.env", tmp_path / ".env"
    cfg.init_secrets(secrets_file)
    before = cfg.read_env_file(secrets_file)
    env_file.write_text("LLM_PROVIDER_MODEL=openai/x\n")
    env_file.write_text(cfg.ENV_EXAMPLE.read_text())  # recriado a partir do exemplo
    settings = cfg.Settings.load(env_file, secrets_file)
    assert settings.litellm_master_key == before["LITELLM_MASTER_KEY"]
    assert cfg.read_env_file(secrets_file) == before
    assert "LITELLM_MASTER_KEY" not in cfg.ENV_EXAMPLE.read_text().split("# ---")[-1]


def test_settings_require_master_key(tmp_path):
    with pytest.raises(cfg.ConfigError, match="gateway init"):
        cfg.Settings.load(tmp_path / ".env", tmp_path / ".secrets.env")


def test_role_alias_and_mock_mode(tmp_path):
    s = tmp_path / ".secrets.env"
    cfg.init_secrets(s)
    (tmp_path / ".env").write_text("LITELLM_HOST_PORT=4999\nFACTORY_BUDGET_REVIEW_USD=0.7\n")
    settings = cfg.Settings.load(tmp_path / ".env", s)
    assert settings.litellm_url == "http://127.0.0.1:4999"
    assert settings.alias("review") == "factory-review" and settings.budgets_usd["review"] == 0.7
    (tmp_path / ".env").write_text("FACTORY_MODEL_MODE=mock-model\n")
    assert cfg.Settings.load(tmp_path / ".env", s).alias("dev") == "mock-model"


def test_compose_uses_both_env_files():
    cmd = compose_command("up", "-d")
    files = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--env-file"]
    assert files == [str(cfg.ENV_FILE), str(cfg.SECRETS_FILE)]


def test_secret_files_are_git_ignored():
    out = subprocess.run(
        ["git", "check-ignore", str(cfg.ENV_FILE), str(cfg.SECRETS_FILE)],
        cwd=cfg.REPO_ROOT, capture_output=True, text=True,
    ).stdout.split()
    assert out == [str(cfg.ENV_FILE), str(cfg.SECRETS_FILE)]


def test_server_local_files_are_git_ignored():
    paths = [str(cfg.REPOS_FILE), str(cfg.PANEL_DIR / "node_modules" / "x"), str(cfg.PANEL_DIST / "index.html")]
    out = subprocess.run(["git", "check-ignore", *paths], cwd=cfg.REPO_ROOT, capture_output=True, text=True).stdout.split()
    assert out == paths


def test_compose_keeps_server_db_off_the_sandbox_network(tmp_path):
    import json
    import shutil

    if shutil.which("docker") is None:
        pytest.skip("docker não instalado")
    env = tmp_path / "compose.env"
    env.write_text("LITELLM_MASTER_KEY=sk-x\nLITELLM_DB_PASSWORD=x\nFACTORY_DB_PASSWORD=y\n")
    base = ["docker", "compose", "--env-file", str(env), "-f", str(cfg.DOCKER_DIR / "compose.yaml")]
    default = subprocess.run([*base, "config", "--services"], capture_output=True, text=True)
    if default.returncode != 0:
        pytest.skip(f"docker compose indisponível: {default.stderr[:200]}")
    assert sorted(default.stdout.split()) == ["litellm", "litellm-db", "server-db"]
    full = json.loads(subprocess.run([*base, "--profile", "keycloak", "config", "--format", "json"],
                                     capture_output=True, text=True, check=True).stdout)["services"]
    assert "keycloak" in full
    assert list(full["server-db"]["networks"]) == ["server"]
    assert all(p["host_ip"] == "127.0.0.1" for name in ("server-db", "keycloak") for p in full[name]["ports"])
    assert "server" not in full["litellm"]["networks"] and "sandbox" not in full["keycloak"]["networks"]


def test_toy_repo_command(tmp_path):
    dest = tmp_path / "alvo"
    assert main(["toy-repo", str(dest)]) == 0
    log = subprocess.run(["git", "log", "--oneline"], cwd=dest, capture_output=True, text=True).stdout
    assert len(log.splitlines()) == 1
    assert (dest / "openspec" / "config.yaml").exists()
