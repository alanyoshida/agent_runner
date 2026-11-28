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


def test_toy_repo_command(tmp_path):
    dest = tmp_path / "alvo"
    assert main(["toy-repo", str(dest)]) == 0
    log = subprocess.run(["git", "log", "--oneline"], cwd=dest, capture_output=True, text=True).stdout
    assert len(log.splitlines()) == 1
    assert (dest / "openspec" / "config.yaml").exists()
