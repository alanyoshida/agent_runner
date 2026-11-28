"""Ciclo de vida do sandbox: container descartável com `opencode serve` e o repositório-alvo.

- Uma chave virtual do LiteLLM por execução; a chave real nunca entra no container.
- Servidor publicado só em 127.0.0.1, numa porta livre, com senha gerada por execução.
- Remoção encerra o container e revoga a chave, mas preserva o workspace no disco.
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from orcspike.config import (
    AGENT_IMAGE,
    FIXTURES_DIR,
    LITELLM_INTERNAL_URL,
    MODEL_ALIAS,
    RUNS_DIR,
    SANDBOX_NETWORK,
    Settings,
)
from orcspike.gateway import Gateway, VirtualKey

LABEL = "orcspike.run"
CONTAINER_PORT = 4096
RESERVED_HOST_PORTS = {4096}
ACTIVE_MARKER = "ACTIVE"


class SandboxError(RuntimeError):
    pass


@dataclass
class Sandbox:
    run_id: str
    container: str
    base_url: str
    password: str
    workspace: Path
    run_dir: Path
    key: VirtualKey
    model: str
    removed: bool = field(default=False, compare=False)

    @property
    def auth(self) -> tuple[str, str]:
        return ("opencode", self.password)

    def client(self, timeout: float | None = 30.0) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, auth=self.auth, timeout=timeout)

    def exec(self, *cmd: str, timeout: float = 600) -> subprocess.CompletedProcess[str]:
        """Executa um comando dentro do sandbox, em /workspace, fora da sessão do agente."""
        return subprocess.run(
            ["docker", "exec", "-w", "/workspace", self.container, *cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
        )


def _docker(*args: str, check: bool = True, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise SandboxError(f"docker {args[0]} falhou: {proc.stderr.strip()[:500]}")
    return proc


def free_port() -> int:
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in RESERVED_HOST_PORTS:
            return port


def container_logs(container: str, tail: int = 40) -> str:
    proc = _docker("logs", "--tail", str(tail), container, check=False)
    return (proc.stdout + proc.stderr).strip()


def _container_running(container: str) -> bool:
    proc = _docker("inspect", "-f", "{{.State.Running}}", container, check=False)
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def mark_active(run_dir: Path) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / ACTIVE_MARKER).write_text(str(os.getpid()))


def mark_inactive(run_dir: Path) -> None:
    (run_dir / ACTIVE_MARKER).unlink(missing_ok=True)


def is_run_active(run_dir: Path) -> bool:
    marker = run_dir / ACTIVE_MARKER
    if not marker.exists():
        return False
    try:
        pid = int(marker.read_text().strip())
        os.kill(pid, 0)
    except (ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True
    return True


def provision(
    run_id: str,
    settings: Settings,
    gateway: Gateway,
    *,
    model: str = MODEL_ALIAS,
    seed: Path | None = None,
    runs_dir: Path = RUNS_DIR,
    budget_usd: float | None = None,
    entrypoint: list[str] | None = None,
    ready_timeout_s: float | None = None,
) -> Sandbox:
    """Cria a chave virtual e o container e espera o servidor OpenCode responder.

    Se o servidor não ficar pronto no prazo, remove o que criou e falha com a saída do container.
    """
    seed = (seed or FIXTURES_DIR / "toy-repo").resolve()
    run_dir = (runs_dir / run_id).resolve()
    workspace = run_dir / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    mark_active(run_dir)

    container = f"orcspike-{run_id}"
    port = free_port()
    password = secrets.token_urlsafe(24)
    key = gateway.create_key(run_id, max_budget_usd=budget_usd or settings.run_budget_usd, models=[model])

    env_file = run_dir / ".sandbox.env"
    env_file.write_text(
        "\n".join(
            [
                f"ORCSPIKE_LLM_BASE_URL={LITELLM_INTERNAL_URL}/v1",
                f"ORCSPIKE_LLM_KEY={key.key}",
                f"ORCSPIKE_MODEL={model}",
                f"OPENCODE_SERVER_PASSWORD={password}",
            ]
        )
        + "\n"
    )
    env_file.chmod(0o600)

    args = [
        "run", "-d",
        "--name", container,
        "--label", f"{LABEL}={run_id}",
        "--user", f"{os.getuid()}:{os.getgid()}",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--cpus", "2",
        "--memory", "2g",
        "--pids-limit", "512",
        "--network", SANDBOX_NETWORK,
        "-p", f"127.0.0.1:{port}:{CONTAINER_PORT}",
        "-v", f"{seed}:/seed:ro",
        "-v", f"{workspace}:/workspace",
        "--env-file", str(env_file),
    ]
    if entrypoint:
        args += ["--entrypoint", entrypoint[0]]
    args.append(AGENT_IMAGE)
    if entrypoint:
        args += entrypoint[1:]

    sandbox = Sandbox(
        run_id=run_id,
        container=container,
        base_url=f"http://127.0.0.1:{port}",
        password=password,
        workspace=workspace,
        run_dir=run_dir,
        key=key,
        model=model,
    )
    try:
        _docker(*args)
    except SandboxError:
        env_file.unlink(missing_ok=True)
        _discard(sandbox, gateway)
        raise
    finally:
        # O container já leu as variáveis; o arquivo com a chave virtual não fica no disco.
        env_file.unlink(missing_ok=True)

    deadline = time.monotonic() + (ready_timeout_s or settings.ready_timeout_s)
    last_error = "sem resposta"
    with sandbox.client(timeout=5) as client:
        while time.monotonic() < deadline:
            if not _container_running(container):
                last_error = "o container encerrou antes de ficar pronto"
                break
            try:
                if client.get("/command").status_code == 200:
                    return sandbox
                last_error = "o servidor respondeu com erro"
            except httpx.HTTPError as exc:
                last_error = type(exc).__name__
            time.sleep(1)

    logs = container_logs(container)
    _discard(sandbox, gateway)
    raise SandboxError(f"sandbox {run_id} não ficou pronto ({last_error}). Saída recente do container:\n{logs}")


def _discard(sandbox: Sandbox, gateway: Gateway) -> None:
    _docker("rm", "-f", sandbox.container, check=False)
    try:
        gateway.revoke(sandbox.key.key)
    finally:
        mark_inactive(sandbox.run_dir)
        sandbox.removed = True


def remove(sandbox: Sandbox, gateway: Gateway) -> None:
    """Encerra o container e revoga a chave. O workspace fica no disco para inspeção."""
    if sandbox.removed:
        return
    _discard(sandbox, gateway)


def list_sandboxes() -> dict[str, str]:
    """Containers do orcspike existentes, como {run_id: nome do container}."""
    proc = _docker("ps", "-a", "--filter", f"label={LABEL}", "--format", f'{{{{.Label "{LABEL}"}}}} {{{{.Names}}}}')
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        run_id, _, name = line.strip().partition(" ")
        if run_id:
            out[run_id] = name
    return out


def cleanup_orphans(gateway: Gateway, *, runs_dir: Path = RUNS_DIR) -> list[str]:
    """Remove sandboxes e revoga chaves de execuções que não estão mais ativas.

    Uma execução é ativa enquanto o marcador ACTIVE existe e o processo dono dele vive.
    Devolve os run_id limpos.
    """
    cleaned: list[str] = []
    containers = list_sandboxes()
    keys = gateway.list_run_keys()
    for run_id in sorted(set(containers) | set(keys)):
        run_dir = runs_dir / run_id
        if is_run_active(run_dir):
            continue
        if run_id in containers:
            _docker("rm", "-f", containers[run_id], check=False)
        if run_id in keys:
            gateway.revoke(keys[run_id])
        mark_inactive(run_dir) if run_dir.exists() else None
        cleaned.append(run_id)
    return cleaned
