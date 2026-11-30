"""Tarefa 1.2 (change add-declarative-flows): agentes do OpenCode declarados num opencode.json gerado por Run.

Sobe um sandbox com a imagem do agente da fábrica, um diretório de trabalho vazio e um opencode.json com
dois agentes, cada um com o seu provider (e a sua chave virtual), o seu system prompt e as suas permissões:

- `alfa`: modelo `factory-dev`, system prompt com o marcador ALFA-7731, bash liberado;
- `beta`: modelo `factory-review`, system prompt com o marcador BETA-2209, bash negado.

Envia uma mensagem a cada agente e confere, no histórico da sessão, o modelo usado, o marcador do system
prompt repetido pelo modelo e se o bash rodou. Gasta alguns centavos do modelo real. Precisa do gateway da
fábrica no ar e de factory/.env e factory/.secrets.env.

    uv run --project factory python factory/probes/opencode_agents.py
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

from factory.config import AGENT_IMAGE, LITELLM_INTERNAL_URL, SANDBOX_NETWORK, Settings
from factory.gateway import Gateway

OUT = Path(__file__).resolve().parent / "out"
RUN_ID = f"probe-agents-{secrets.token_hex(3)}"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def config(models: dict[str, str]) -> dict:
    providers, agents = {}, {}
    spec = {
        "alfa": ("Você é o agente ALFA. Quando pedirem o seu marcador, responda exatamente ALFA-7731.", "allow"),
        "beta": ("Você é o agente BETA. Quando pedirem o seu marcador, responda exatamente BETA-2209.", "deny"),
    }
    for name, (prompt, bash) in spec.items():
        provider = f"litellm-{name}"
        providers[provider] = {
            "npm": "@ai-sdk/openai-compatible",
            "name": f"LiteLLM ({name})",
            "options": {"baseURL": "{env:FACTORY_LLM_BASE_URL}", "apiKey": f"{{env:FACTORY_KEY_{name.upper()}}}"},
            "models": {models[name]: {"name": models[name], "tool_call": True}},
        }
        agents[name] = {
            "mode": "primary",
            "model": f"{provider}/{models[name]}",
            "prompt": prompt,
            "permission": {"bash": bash, "edit": "allow", "read": "allow", "webfetch": "deny"},
        }
    return {
        "$schema": "https://opencode.ai/config.json",
        "autoupdate": False,
        "share": "disabled",
        "provider": providers,
        "enabled_providers": list(providers),
        "model": agents["alfa"]["model"],
        "small_model": agents["alfa"]["model"],
        "agent": agents,
        "permission": {"read": "allow", "edit": "allow", "glob": "allow", "grep": "allow", "list": "allow",
                       "bash": "allow", "webfetch": "deny", "question": "deny", "task": "deny"},
    }


def wait_ready(client: httpx.Client, timeout: float = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if client.get("/agent").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError("OpenCode não ficou pronto")


def wait_idle(client: httpx.Client, sid: str, timeout: float = 180) -> None:
    deadline = time.time() + timeout
    time.sleep(2)
    while time.time() < deadline:
        status = client.get("/session/status").json()
        if (status.get(sid) or {}).get("type", "idle") == "idle":
            return
        time.sleep(1)
    raise RuntimeError("sessão não terminou")


def summarize(messages: list[dict]) -> dict:
    out = {"assistant": []}
    for m in messages:
        info = m["info"]
        if info.get("role") != "assistant":
            continue
        tools = [{"tool": p.get("tool"), "status": (p.get("state") or {}).get("status"),
                  "output": str((p.get("state") or {}).get("output") or (p.get("state") or {}).get("error"))[:200]}
                 for p in m["parts"] if p.get("type") == "tool"]
        text = " ".join(p.get("text", "") for p in m["parts"] if p.get("type") == "text")
        out["assistant"].append({"agent": info.get("agent") or info.get("mode"), "provider": info.get("providerID"),
                                 "model": info.get("modelID"), "text": text[:300], "tools": tools,
                                 "error": info.get("error")})
    return out


def main() -> None:
    settings = Settings.load()
    gateway = Gateway(settings.litellm_url, settings.litellm_master_key)
    models = {"alfa": "factory-dev", "beta": "factory-review"}
    work = Path(tempfile.mkdtemp(prefix="opencode-agents-"))
    (work / "workspace").mkdir()
    (work / "opencode.json").write_text(json.dumps(config(models), indent=2))
    keys = {name: gateway.create_key(RUN_ID, name, max_budget_usd=0.05, models=[models[name]],
                                     runs_dir=str(work)).key for name in models}
    password = secrets.token_urlsafe(16)
    port = free_port()
    container = f"orcfactory-{RUN_ID}"
    env = work / ".env"
    env.write_text("\n".join([f"FACTORY_LLM_BASE_URL={LITELLM_INTERNAL_URL}/v1",
                              f"FACTORY_KEY_ALFA={keys['alfa']}", f"FACTORY_KEY_BETA={keys['beta']}",
                              f"OPENCODE_SERVER_PASSWORD={password}",
                              "OPENCODE_CONFIG=/opt/run/opencode.json"]) + "\n")
    os.chmod(env, 0o600)
    result: dict = {"run_id": RUN_ID}
    try:
        subprocess.run(["docker", "run", "-d", "--name", container, "--user", f"{os.getuid()}:{os.getgid()}",
                        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--network", SANDBOX_NETWORK,
                        "-p", f"127.0.0.1:{port}:4096", "-v", f"{work / 'workspace'}:/workspace",
                        "-v", f"{work / 'opencode.json'}:/opt/run/opencode.json:ro", "--env-file", str(env),
                        "--entrypoint", "opencode", AGENT_IMAGE, "serve", "--hostname", "0.0.0.0", "--port", "4096"],
                       check=True, capture_output=True, text=True)
        env.unlink()
        client = httpx.Client(base_url=f"http://127.0.0.1:{port}", auth=("opencode", password), timeout=30)
        wait_ready(client)
        agents = client.get("/agent").json()
        result["agents"] = {a["name"]: {"model": a.get("model"), "mode": a.get("mode"),
                                        "prompt_starts": (a.get("prompt") or "")[:40],
                                        "permission": a.get("permission")} for a in agents if a["name"] in models}
        for name in models:
            sid = client.post("/session", json={"title": f"sonda {name}"}).json()["id"]
            text = ("Primeiro, diga qual é o seu marcador. Depois, rode o comando `echo SONDA-BASH` com a "
                    "ferramenta bash e diga o que ela devolveu. Se a ferramenta não estiver disponível, diga isso.")
            r = client.post(f"/session/{sid}/prompt_async", json={"agent": name, "parts": [{"type": "text", "text": text}]})
            result.setdefault("prompt_status", {})[name] = r.status_code
            wait_idle(client, sid)
            result[f"session_{name}"] = summarize(client.get(f"/session/{sid}/message").json())
            result.setdefault("permission_requests", {})[name] = client.get("/permission").json() if \
                client.get("/permission").status_code == 200 else "rota ausente"
        result["spend"] = {name: gateway.spend(key).spend_usd for name, key in keys.items()}
    finally:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True)
        for key in keys.values():
            gateway.revoke(key)
    OUT.mkdir(exist_ok=True)
    (OUT / "opencode_agents.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
