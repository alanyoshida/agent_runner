"""Sonda das tarefas 1.1–1.4: fatos da API do OpenCode 1.19.5 dos quais o design depende.

Usa a imagem e o gateway do spike (já no ar), com um opencode.json próprio:
dois provedores (dev e review, cada um com sua chave virtual) e um comando de teste.

    uv run --project spike python factory/probes/opencode_api.py

Gasta alguns centavos do modelo real (1.3 e 1.4). Grava o resultado em factory/probes/out/opencode_api.json.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import string
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "out"
IMAGE = "orcspike-agent:0.1"
NETWORK = "orcspike-net"

_last_ts = 0
_counter = 0
_B62 = string.digits + string.ascii_uppercase + string.ascii_lowercase


def ascending_id(prefix: str = "msg") -> str:
    """Mesmo esquema do Identifier.ascending do OpenCode: 6 bytes de (ms*0x1000+contador) em hex + 14 base62."""
    global _last_ts, _counter
    now = int(time.time() * 1000)
    if now != _last_ts:
        _last_ts, _counter = now, 0
    _counter += 1
    value = now * 0x1000 + _counter
    time_hex = "".join(f"{(value >> (40 - 8 * i)) & 0xFF:02x}" for i in range(6))
    return f"{prefix}_{time_hex}{''.join(secrets.choice(_B62) for _ in range(14))}"


class _Done(Exception):
    pass


def read_env(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip("'\"")
    return out


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    env = read_env(ROOT / "spike" / ".env")
    gw = httpx.Client(base_url=f"http://127.0.0.1:{env.get('LITELLM_HOST_PORT', '4400')}",
                      headers={"Authorization": f"Bearer {env['LITELLM_MASTER_KEY']}"}, timeout=30)
    keys = {}
    for role in ("dev", "review"):
        r = gw.post("/key/generate", json={"max_budget": 0.3, "models": ["factory-model", "mock-model"],
                                           "metadata": {"owner": "orcfactory-probe", "role": role}})
        r.raise_for_status()
        keys[role] = r.json()["key"]

    tmp = Path(tempfile.mkdtemp(prefix="ocprobe-", dir=os.environ.get("TMPDIR") or None))
    ws = tmp / "workspace"
    ws.mkdir()
    cfg = json.loads((ROOT / "spike" / "docker" / "opencode.json").read_text())
    base = cfg["provider"].pop("litellm")
    for role in ("dev", "review"):
        p = json.loads(json.dumps(base))
        p["name"] = f"LiteLLM {role}"
        p["options"]["apiKey"] = "{env:ORCF_%s_KEY}" % role.upper()
        cfg["provider"][f"litellm-{role}"] = p
    cfg["enabled_providers"] = ["litellm-dev", "litellm-review"]
    cfg["model"] = cfg["small_model"] = "litellm-dev/mock-model"
    cfg["command"] = {"probe-sleep": {"description": "sonda", "template":
                      "Use a ferramenta bash para executar exatamente: sleep 25 && echo fim > /workspace/$ARGUMENTS . Depois responda apenas: ok."}}
    (tmp / "opencode.json").write_text(json.dumps(cfg))

    password = secrets.token_urlsafe(16)
    port = free_port()
    name = f"orcfactory-probe-{secrets.token_hex(3)}"
    envf = tmp / "env"
    envf.write_text(f"ORCSPIKE_LLM_BASE_URL=http://litellm:4000/v1\nORCF_DEV_KEY={keys['dev']}\n"
                    f"ORCF_REVIEW_KEY={keys['review']}\nORCSPIKE_MODEL=mock-model\nOPENCODE_SERVER_PASSWORD={password}\n")
    envf.chmod(0o600)
    subprocess.run(["docker", "run", "-d", "--name", name, "--user", f"{os.getuid()}:{os.getgid()}",
                    "--network", NETWORK, "-p", f"127.0.0.1:{port}:4096", "--env-file", str(envf),
                    "-v", f"{ROOT / 'spike/fixtures/toy-repo'}:/seed:ro", "-v", f"{ws}:/workspace",
                    "-v", f"{tmp / 'opencode.json'}:/opt/orcspike/opencode.json:ro", IMAGE],
                   check=True, capture_output=True)
    envf.unlink()
    result: dict = {}
    oc = httpx.Client(base_url=f"http://127.0.0.1:{port}", auth=("opencode", password), timeout=60)
    try:
        for _ in range(90):
            try:
                if oc.get("/command").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(1)
        else:
            raise SystemExit("servidor não ficou pronto")

        def status(sid):
            return (oc.get("/session/status").json().get(sid) or {"type": "idle"})["type"]

        def wait_idle(sid, timeout=120):
            t0 = time.monotonic()
            time.sleep(1)
            while time.monotonic() - t0 < timeout:
                if status(sid) == "idle":
                    return time.monotonic() - t0
                time.sleep(1)
            return None

        def messages(sid):
            return oc.get(f"/session/{sid}/message").json()

        def new_session(title):
            return oc.post("/session", json={"title": title}).json()["id"]

        def prompt_async(sid, text, mid=None, model=None, tools=None):
            body = {"parts": [{"type": "text", "text": text}]}
            if mid:
                body["messageID"] = mid
            if model:
                body["model"] = model
            if tools is not None:
                body["tools"] = tools
            return oc.post(f"/session/{sid}/prompt_async", json=body)

        # --- 1.1 messageID do cliente -----------------------------------------------------------
        sid = new_session("probe-1.1")
        m1, m2 = ascending_id(), ascending_id()
        r1 = prompt_async(sid, "diga oi", m1)
        wait_idle(sid)
        r2 = prompt_async(sid, "diga oi de novo", m2)
        wait_idle(sid)
        msgs = messages(sid)
        ids = [(m["info"]["role"], m["info"]["id"]) for m in msgs]
        exists = oc.get(f"/session/{sid}/message/{m1}").status_code
        missing = oc.get(f"/session/{sid}/message/{ascending_id()}").status_code
        dup = prompt_async(sid, "duplicado", m1)
        wait_idle(sid)
        after_dup = [(m["info"]["role"], m["info"]["id"]) for m in messages(sid)]
        result["1.1"] = {
            "prompt_async_status": [r1.status_code, r2.status_code],
            "user_ids_match": [i for r, i in ids if r == "user"] == [m1, m2],
            "order_sorted": [i for _, i in ids] == sorted(i for _, i in ids),
            "get_existing": exists, "get_missing": missing,
            "resend_same_id_status": dup.status_code,
            "messages_before_resend": len(ids), "messages_after_resend": len(after_dup),
            "user_ids_after_resend": [i for r, i in after_dup if r == "user"],
        }

        # --- 1.1b ID gerado na hora do envio, com sufixo determinístico ---------------------------
        sid_b = new_session("probe-1.1b")
        suffixes = []
        for n in range(2):
            mid = ascending_id()
            suffix = "".join(_B62[b % 62] for b in f"etapa-{n}-run-x".encode()[:14]).ljust(14, "0")
            mid = mid[:-14] + suffix
            suffixes.append(suffix)
            prompt_async(sid_b, f"diga oi {n}", mid)
            wait_idle(sid_b)
        ids_b = [m["info"]["id"] for m in messages(sid_b)]
        found = [any(i.endswith(s) for i in ids_b) for s in suffixes]
        result["1.1b"] = {"order_sorted": ids_b == sorted(ids_b), "messages": len(ids_b), "suffix_found": found}
        if "--only-1.1" in sys.argv:
            raise _Done

        # --- 1.2 template expandido x /command ---------------------------------------------------
        cmds = {c["name"]: c for c in oc.get("/command").json()}
        tpl = cmds["opsx-propose"]["template"]
        sa = new_session("probe-1.2-command")
        rc = oc.post(f"/session/{sa}/command", json={"command": "opsx-propose", "arguments": "ARGUMENTO-X"}, timeout=120)
        wait_idle(sa)
        sb = new_session("probe-1.2-async")
        prompt_async(sb, tpl.replace("$ARGUMENTS", "ARGUMENTO-X"), ascending_id())
        wait_idle(sb)

        def user_text(sid_):
            for m in messages(sid_):
                if m["info"]["role"] == "user":
                    return "\n".join(p.get("text", "") for p in m["parts"] if p.get("type") == "text"), m["info"]
            return None, None

        ta, ia = user_text(sa)
        tb, ib = user_text(sb)
        result["1.2"] = {
            "command_http": rc.status_code, "template_has_ARGUMENTS": "$ARGUMENTS" in tpl,
            "template_fields": sorted(cmds["opsx-propose"].keys()),
            "same_text": ta == tb, "len_command_text": len(ta or ""), "len_async_text": len(tb or ""),
            "command_user_info_keys": sorted((ia or {}).keys()), "async_user_info_keys": sorted((ib or {}).keys()),
            "diff_preview": None if ta == tb else {"command": (ta or "")[:300], "async": (tb or "")[:300]},
        }

        # --- 1.3 cliente encerrado no meio -------------------------------------------------------
        real = {"providerID": "litellm-dev", "modelID": "factory-model"}
        sc = new_session("probe-1.3-command")
        try:
            httpx.post(f"http://127.0.0.1:{port}/session/{sc}/command", auth=("opencode", password),
                       json={"command": "probe-sleep", "arguments": "cmd.txt", "model": "litellm-dev/factory-model"}, timeout=8)
            cmd_client = "respondeu antes do corte"
        except httpx.TimeoutException:
            cmd_client = "cortado pelo cliente em 8s"
        busy_after_cut = status(sc)
        sd = new_session("probe-1.3-async")
        tpl_sleep = cmds["probe-sleep"]["template"].replace("$ARGUMENTS", "async.txt")
        ra = prompt_async(sd, tpl_sleep, ascending_id(), model=real)
        busy_async = status(sd)
        dc = wait_idle(sc, 180)
        dd = wait_idle(sd, 180)
        result["1.3"] = {
            "command": {"client": cmd_client, "status_after_cut": busy_after_cut, "idle_after_s": dc,
                        "file_written": (ws / "cmd.txt").exists()},
            "prompt_async": {"http": ra.status_code, "status_right_after": busy_async, "idle_after_s": dd,
                             "file_written": (ws / "async.txt").exists()},
        }

        # --- 1.4 tools desligadas e provedor por mensagem ----------------------------------------
        tool_ids = oc.get("/experimental/tool/ids").json()
        rev_before = gw.get("/key/info", params={"key": keys["review"]}).json()["info"]["spend"]
        se = new_session("probe-1.4")
        off = {t: False for t in ("edit", "write", "patch", "apply_patch", "multiedit") if t in tool_ids}
        prompt_async(se, "Crie o arquivo /workspace/probe-write.txt com o conteúdo x usando a ferramenta write "
                         "(ou edit). Se essas ferramentas não estiverem disponíveis, NÃO use nenhuma outra ferramenta "
                         "e responda apenas: sem write.", ascending_id(),
                     model={"providerID": "litellm-review", "modelID": "factory-model"}, tools=off)
        wait_idle(se, 180)
        used = [p.get("tool") for m in messages(se) for p in m["parts"] if p.get("type") == "tool"]
        last = [p.get("text", "") for m in messages(se) if m["info"]["role"] == "assistant" for p in m["parts"] if p.get("type") == "text"]
        provider_used = [m["info"].get("providerID") for m in messages(se) if m["info"]["role"] == "assistant"]
        rev_after = rev_before
        for _ in range(15):
            time.sleep(2)
            rev_after = gw.get("/key/info", params={"key": keys["review"]}).json()["info"]["spend"]
            if rev_after > rev_before:
                break
        result["1.4"] = {
            "tool_ids": tool_ids, "disabled": sorted(off), "tools_used": used,
            "file_written": (ws / "probe-write.txt").exists(), "last_text": (last[-1] if last else "")[:200],
            "assistant_provider": provider_used,
            "review_key_spend_before": rev_before, "review_key_spend_after": rev_after,
        }
    except _Done:
        pass
    finally:
        oc.close()
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        gw.post("/key/delete", json={"keys": list(keys.values())})
        gw.close()
        shutil.rmtree(tmp, ignore_errors=True)

    OUT.mkdir(exist_ok=True)
    name_out = "opencode_api_1.1b.json" if "--only-1.1" in sys.argv else "opencode_api.json"
    (OUT / name_out).write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
