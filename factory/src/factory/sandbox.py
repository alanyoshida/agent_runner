"""Ciclo de vida do sandbox de uma frente: container descartável com `opencode serve` num clone do alvo.

- O agente trabalha num clone (`git clone --no-hardlinks`) do repositório-alvo, na pasta da execução,
  na branch `factory/<run_id>`. O repositório original não é tocado.
- Uma chave virtual por papel (dev e review no sandbox, product no host); a chave real nunca entra no container.
- O provisionamento recusa modelo sem preço antes de criar qualquer coisa.
- Endereço, senha do servidor e chaves ficam em `runs/<run_id>/sandbox.json` (600), fora do estado do grafo,
  para reencontrar o sandbox depois de um reinício (`attach`).
- A limpeza só remove sandboxes de frentes encerradas (`final.json`) ou sem pasta: frente em pausa fica.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from factory.config import (
    AGENT_IMAGE,
    LITELLM_INTERNAL_URL,
    ROLES,
    SANDBOX_LABEL,
    SANDBOX_NETWORK,
    Settings,
)
from factory.gateway import Gateway

CONTAINER_PORT = 4096
RESERVED_HOST_PORTS = {4096}
SANDBOX_FILE = "sandbox.json"
FINAL_FILE = "final.json"
RUN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,62}$")


class SandboxError(RuntimeError):
    pass


class SandboxLost(SandboxError):
    """O container da execução não existe mais (o workspace continua no disco)."""


@dataclass
class SandboxInfo:
    run_id: str
    container: str
    port: int
    password: str
    branch: str
    keys: dict[str, str] = field(default_factory=dict)  # papel -> chave virtual
    models: dict[str, str] = field(default_factory=dict)  # papel -> alias do gateway


@dataclass
class Sandbox:
    info: SandboxInfo
    run_dir: Path

    @property
    def run_id(self) -> str:
        return self.info.run_id

    @property
    def container(self) -> str:
        return self.info.container

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.info.port}"

    @property
    def auth(self) -> tuple[str, str]:
        return ("opencode", self.info.password)

    @property
    def workspace(self) -> Path:
        return self.run_dir / "workspace"

    def client(self, timeout: float | None = 30.0) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, auth=self.auth, timeout=timeout)

    def exec(self, *cmd: str, timeout: float = 600) -> subprocess.CompletedProcess:
        """Executa um comando dentro do sandbox, no workspace (conferências e correções triviais)."""
        return subprocess.run(
            ["docker", "exec", "-w", "/workspace", self.container, *cmd],
            capture_output=True, text=True, timeout=timeout,
        )


def _docker(*args: str, check: bool = True, timeout: float = 120) -> subprocess.CompletedProcess:
    proc = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise SandboxError(f"docker {args[0]} falhou: {proc.stderr.strip()[:500]}")
    return proc


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=300)


def free_port() -> int:
    while True:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in RESERVED_HOST_PORTS:
            return port


def container_logs(container: str, tail: int = 40) -> str:
    proc = _docker("logs", "--tail", str(tail), container, check=False)
    return (proc.stdout + proc.stderr).strip()


def container_state(container: str) -> str | None:
    """'running', 'exited'... ou None se o container não existe."""
    proc = _docker("inspect", "-f", "{{.State.Status}}", container, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def _write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.chmod(path, 0o600)


def _save(sandbox: Sandbox) -> None:
    _write_private(sandbox.run_dir / SANDBOX_FILE, json.dumps(asdict(sandbox.info), indent=2))


def _wait_ready(sandbox: Sandbox, timeout_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    last_error = "sem resposta"
    with sandbox.client(timeout=5) as client:
        while time.monotonic() < deadline:
            if container_state(sandbox.container) != "running":
                last_error = "o container encerrou antes de ficar pronto"
                break
            try:
                if client.get("/command").status_code == 200:
                    return
                last_error = "o servidor respondeu com erro"
            except httpx.HTTPError as exc:
                last_error = type(exc).__name__
            time.sleep(1)
    raise SandboxError(
        f"sandbox {sandbox.run_id} não ficou pronto ({last_error}). Saída recente do container:\n{container_logs(sandbox.container)}"
    )


def clone_target(repo: Path, workspace: Path, branch: str) -> None:
    """Clona o alvo na pasta da execução e cria a branch da frente a partir do HEAD dele."""
    if (workspace / ".git").exists():
        return
    workspace.parent.mkdir(parents=True, exist_ok=True)
    proc = _git(workspace.parent, "clone", "-q", "--no-hardlinks", str(repo), workspace.name)
    if proc.returncode != 0:
        raise SandboxError(f"git clone do alvo falhou: {proc.stderr.strip()[:300]}")
    proc = _git(workspace, "checkout", "-q", "-b", branch)
    if proc.returncode != 0:
        raise SandboxError(f"não consegui criar a branch {branch}: {proc.stderr.strip()[:300]}")


def provision(
    run_id: str,
    repo: Path,
    settings: Settings,
    gateway: Gateway,
    *,
    aliases: dict[str, str] | None = None,
    ready_timeout_s: float | None = None,
    image: str = AGENT_IMAGE,
) -> Sandbox:
    """Cria clone, chaves e container e espera o servidor OpenCode responder.

    Falha antes de criar qualquer coisa se algum modelo não tiver preço no gateway. Se o servidor
    não ficar pronto, remove o container e revoga as chaves, com a saída do container no erro.
    """
    if not RUN_ID_RE.match(run_id):
        raise SandboxError(f"run_id inválido: {run_id!r}")
    models = aliases or {role: settings.alias(role) for role in ROLES}
    unpriced = gateway.unpriced(sorted(set(models.values())))
    if unpriced:
        raise SandboxError(
            "modelo sem preço no gateway: " + ", ".join(unpriced)
            + ". Sem preço o gasto não é contabilizado e o orçamento não corta nada; "
            "preencha os preços em factory/.env e rode `factory gateway restart`."
        )

    run_dir = (settings.runs_dir / run_id).resolve()
    branch = f"factory/{run_id}"
    clone_target(repo, run_dir / "workspace", branch)

    info = SandboxInfo(run_id=run_id, container=f"orcfactory-{run_id}", port=free_port(),
                       password=secrets.token_urlsafe(24), branch=branch, models=models)
    sandbox = Sandbox(info=info, run_dir=run_dir)
    try:
        for role in ROLES:
            info.keys[role] = gateway.create_key(run_id, role, max_budget_usd=settings.budgets_usd[role],
                                                 models=[models[role]], runs_dir=str(run_dir.parent)).key
        _save(sandbox)
        env_file = run_dir / ".sandbox.env"
        _write_private(env_file, "\n".join([
            f"FACTORY_LLM_BASE_URL={LITELLM_INTERNAL_URL}/v1",
            f"FACTORY_DEV_KEY={info.keys['dev']}",
            f"FACTORY_REVIEW_KEY={info.keys['review']}",
            f"FACTORY_DEV_MODEL={models['dev']}",
            f"OPENCODE_SERVER_PASSWORD={info.password}",
        ]) + "\n")
        try:
            _docker(
                "run", "-d",
                "--name", info.container,
                "--label", f"{SANDBOX_LABEL}={run_id}",
                "--label", f"{SANDBOX_LABEL}.runs_dir={run_dir.parent}",
                "--user", f"{os.getuid()}:{os.getgid()}",
                "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges",
                "--cpus", "2", "--memory", "2g", "--pids-limit", "512",
                "--network", SANDBOX_NETWORK,
                "-p", f"127.0.0.1:{info.port}:{CONTAINER_PORT}",
                "-v", f"{sandbox.workspace}:/workspace",
                "--env-file", str(env_file),
                image,
            )
        finally:
            # O container já leu as variáveis; o arquivo com as chaves não fica no disco.
            env_file.unlink(missing_ok=True)
        _wait_ready(sandbox, ready_timeout_s or settings.ready_timeout_s)
        return sandbox
    except BaseException:
        _discard(sandbox, gateway)
        raise


def read_info(run_dir: Path) -> SandboxInfo | None:
    """Dados do sandbox de uma execução, ou None se não há registro ou ele já foi removido. Só lê."""
    path = run_dir / SANDBOX_FILE
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    if data.get("removed") or "password" not in data:
        return None
    return SandboxInfo(**data)


def session_messages(info: SandboxInfo, session_id: str, *, timeout: float = 10) -> list[dict]:
    """Histórico de uma sessão do OpenCode do sandbox (com a senha, só no host)."""
    resp = httpx.get(f"http://127.0.0.1:{info.port}/session/{session_id}/message",
                     auth=("opencode", info.password), timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def attach(run_id: str, runs_dir: Path, *, ready_timeout_s: float = 60) -> Sandbox:
    """Reencontra o sandbox de uma execução pelo `sandbox.json`. Religa o container se ele estiver parado.

    Levanta `SandboxLost` se o container não existe mais.
    """
    run_dir = (runs_dir / run_id).resolve()
    path = run_dir / SANDBOX_FILE
    if not path.exists():
        raise SandboxLost(f"sem registro do sandbox de {run_id} ({path})")
    info = SandboxInfo(**json.loads(path.read_text()))
    sandbox = Sandbox(info=info, run_dir=run_dir)
    state = container_state(info.container)
    if state is None:
        raise SandboxLost(f"o sandbox de {run_id} foi perdido; o último commit conferido está em {sandbox.workspace}")
    if state != "running":
        _docker("start", info.container)
    _wait_ready(sandbox, ready_timeout_s)
    return sandbox


def _discard(sandbox: Sandbox, gateway: Gateway) -> None:
    _docker("rm", "-f", sandbox.container, check=False)
    gateway.revoke_run(sandbox.run_id)
    path = sandbox.run_dir / SANDBOX_FILE
    if path.exists():
        # Sem credenciais depois da remoção; fica só o que ajuda a inspecionar.
        _write_private(path, json.dumps({"run_id": sandbox.run_id, "branch": sandbox.info.branch, "removed": True}))


def remove(sandbox: Sandbox, gateway: Gateway) -> None:
    """Encerra o container e revoga as chaves da execução. O workspace fica no disco."""
    _discard(sandbox, gateway)


def cleanup_run(run_id: str, run_dir: Path, gateway: Gateway) -> None:
    """Remove o container e revoga as chaves de uma execução, exista ou não o `sandbox.json`."""
    _docker("rm", "-f", f"orcfactory-{run_id}", check=False)
    gateway.revoke_run(run_id)
    path = run_dir / SANDBOX_FILE
    if path.exists():
        data = json.loads(path.read_text())
        _write_private(path, json.dumps({"run_id": run_id, "branch": data.get("branch"), "removed": True}))


def mark_final(run_dir: Path, data: dict) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / FINAL_FILE).write_text(json.dumps(data, indent=2, ensure_ascii=False))


def is_final(run_dir: Path) -> bool:
    return (run_dir / FINAL_FILE).exists()


def list_sandboxes(runs_dir: Path | None = None) -> dict[str, str]:
    """Containers da fábrica existentes, como {run_id: nome do container} (só os da pasta `runs_dir`, se dada)."""
    filters = ["--filter", f"label={SANDBOX_LABEL}"]
    if runs_dir is not None:
        filters += ["--filter", f"label={SANDBOX_LABEL}.runs_dir={runs_dir.resolve()}"]
    proc = _docker("ps", "-a", *filters, "--format", f'{{{{.Label "{SANDBOX_LABEL}"}}}} {{{{.Names}}}}')
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        run_id, _, name = line.strip().partition(" ")
        if run_id:
            out[run_id] = name
    return out


def cleanup(gateway: Gateway, *, runs_dir: Path) -> list[str]:
    """Remove sandboxes e revoga chaves de execuções encerradas (com `final.json`) ou sem pasta.

    Uma frente em pausa (pasta sem `final.json`) nunca é tocada, por mais tempo que esteja parada.
    Só considera sandboxes e chaves criados para esta mesma pasta de execuções.
    """
    cleaned: list[str] = []
    runs_dir = runs_dir.resolve()
    containers = list_sandboxes(runs_dir)
    keys = gateway.run_keys(runs_dir=str(runs_dir))
    for run_id in sorted(set(containers) | set(keys)):
        run_dir = runs_dir / run_id
        if run_dir.exists() and not is_final(run_dir):
            continue
        if run_id in containers:
            _docker("rm", "-f", containers[run_id], check=False)
        for _, token in keys.get(run_id, []):
            gateway.revoke(token)
        cleaned.append(run_id)
    return cleaned
