"""CLI da fábrica: preparação do gateway, diagnóstico, limpeza e repositório de exemplo.

A frente em si roda pelo `langgraph dev` (LangGraph Studio ou API local); esta CLI só cuida do entorno.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from factory import config as cfg


def compose_command(*args: str, env_file: Path = cfg.ENV_FILE, secrets_file: Path = cfg.SECRETS_FILE) -> list[str]:
    return [
        "docker", "compose",
        "--env-file", str(env_file),
        "--env-file", str(secrets_file),
        "-f", str(cfg.DOCKER_DIR / "compose.yaml"),
        *args,
    ]


def cmd_gateway(args: argparse.Namespace) -> int:
    if args.action == "init":
        created = cfg.init_secrets(cfg.SECRETS_FILE)
        print(f"{cfg.SECRETS_FILE.name}: {'criado' if created else 'já existe, mantido sem alteração'}")
        if not cfg.ENV_FILE.exists():
            print(f"Falta {cfg.ENV_FILE.name}: copie {cfg.ENV_EXAMPLE.name} e preencha o provedor.")
        return 0
    if not cfg.SECRETS_FILE.exists():
        print("Rode `factory gateway init` primeiro.", file=sys.stderr)
        return 2
    if not cfg.ENV_FILE.exists():
        print(f"Falta {cfg.ENV_FILE}: copie {cfg.ENV_EXAMPLE.name} e preencha o provedor.", file=sys.stderr)
        return 2
    extra = {"up": ["up", "-d"], "down": ["down"], "restart": ["up", "-d", "--force-recreate", "litellm"]}[args.action]
    return subprocess.run(compose_command(*extra)).returncode


def cmd_doctor(args: argparse.Namespace) -> int:
    from factory.doctor import run_doctor

    return run_doctor()


def cmd_cleanup(args: argparse.Namespace) -> int:
    from factory import sandbox
    from factory.gateway import Gateway

    settings = cfg.Settings.load()
    with Gateway(settings.litellm_url, settings.litellm_master_key) as gw:
        removed = sandbox.cleanup(gw, runs_dir=settings.runs_dir)
    print("removidos: " + (", ".join(removed) if removed else "nenhum"))
    return 0


def cmd_toy_repo(args: argparse.Namespace) -> int:
    """Copia o toy-repo para `dest` como repositório git com um commit, pronto para ser alvo de uma frente."""
    dest = Path(args.dest).resolve()
    if dest.exists() and any(dest.iterdir()):
        print(f"{dest} já existe e não está vazio", file=sys.stderr)
        return 2
    shutil.copytree(cfg.FIXTURES_DIR / "toy-repo", dest, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))

    def git(*a: str) -> None:
        subprocess.run(["git", *a], cwd=dest, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("-c", "user.name=factory", "-c", "user.email=factory@localhost", "commit", "-q", "-m", "estado inicial")
    print(dest)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="factory", description="Entorno da fábrica (a frente roda pelo langgraph dev).")
    sub = p.add_subparsers(dest="command", required=True)

    g = sub.add_parser("gateway", help="prepara e controla o gateway LiteLLM da fábrica")
    g.add_argument("action", choices=["init", "up", "down", "restart"],
                   help="init: gera os segredos locais; up/down: sobe/derruba; restart: recria o LiteLLM após mudar o .env")
    g.set_defaults(func=cmd_gateway)

    d = sub.add_parser("doctor", help="confere gateway, preço de cada alias e imagem do agente")
    d.set_defaults(func=cmd_doctor)

    c = sub.add_parser("cleanup", help="remove sandboxes e chaves de frentes encerradas (nunca as em pausa)")
    c.set_defaults(func=cmd_cleanup)

    t = sub.add_parser("toy-repo", help="cria uma cópia git do repositório de exemplo para usar como alvo")
    t.add_argument("dest")
    t.set_defaults(func=cmd_toy_repo)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
