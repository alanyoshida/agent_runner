"""Isolamento do sandbox (tarefa 4.6). Grava spike/runs/evidence/isolation.json."""

import json
import socket
import subprocess
import uuid

import httpx
import pytest

from orcspike import sandbox as sbx
from orcspike.config import RUNS_DIR, read_env_file, DEFAULT_ENV_FILE

pytestmark = [pytest.mark.docker, pytest.mark.litellm]


def _lan_ips():
    out = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.split()
    return [ip for ip in out if ":" not in ip and not ip.startswith("127.")]


def test_sandbox_isolation(settings, gateway, tmp_path):
    secrets_to_find = {"LITELLM_MASTER_KEY": settings.litellm_master_key}
    provider_key = read_env_file(DEFAULT_ENV_FILE).get("LLM_PROVIDER_API_KEY", "")
    if provider_key:
        secrets_to_find["LLM_PROVIDER_API_KEY"] = provider_key

    sb = sbx.provision(f"iso-{uuid.uuid4().hex[:8]}", settings, gateway, model="mock-model", runs_dir=tmp_path)
    try:
        env = sb.exec("env").stdout
        uid = sb.exec("id", "-u").stdout.strip()
        found = {}
        for name, value in secrets_to_find.items():
            in_env = value in env
            grep = sb.exec("grep", "-rlF", "--", value, "/workspace", "/home/agent", "/opt", "/tmp", "/etc")
            found[name] = {"in_env": in_env, "files": grep.stdout.split()}
        has_virtual_key = f"ORCSPIKE_LLM_KEY={sb.key.key}" in env
        env_file_left = (sb.run_dir / ".sandbox.env").exists()

        port = int(sb.base_url.rsplit(":", 1)[1])
        lan_results = {}
        for ip in _lan_ips():
            try:
                with socket.create_connection((ip, port), timeout=2):
                    lan_results[ip] = "aceitou"
            except OSError as exc:
                lan_results[ip] = f"recusou ({type(exc).__name__})"
        unauth = httpx.get(f"{sb.base_url}/session").status_code

        evidence = {
            "secrets_checked": sorted(secrets_to_find),
            "provider_key_configured": bool(provider_key),
            "found": found,
            "virtual_key_in_env": has_virtual_key,
            "env_file_left_on_disk": env_file_left,
            "uid_in_container": uid,
            "lan_connections": lan_results,
            "unauthenticated_status": unauth,
        }
        out = RUNS_DIR / "evidence"
        out.mkdir(parents=True, exist_ok=True)
        (out / "isolation.json").write_text(json.dumps(evidence, indent=2, ensure_ascii=False))

        for name, res in found.items():
            assert not res["in_env"] and not res["files"], f"{name} encontrado no sandbox: {res}"
        assert has_virtual_key
        assert not env_file_left
        assert uid != "0"
        assert all(v.startswith("recusou") for v in lan_results.values()), lan_results
        assert unauth == 401
    finally:
        sbx.remove(sb, gateway)
