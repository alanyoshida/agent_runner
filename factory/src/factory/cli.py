"""CLI da fábrica: preparação do gateway, servidor de execuções, diagnóstico, limpeza e repositório de exemplo.

A frente roda pelo servidor próprio (`factory serve`) ou pelo `langgraph dev`, para uso local.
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
        existed = cfg.SECRETS_FILE.exists()
        added = cfg.ensure_secrets(cfg.SECRETS_FILE, cfg.GATEWAY_SECRETS)
        print(f"{cfg.SECRETS_FILE.name}: " + _secrets_message(existed, added))
        if not cfg.ENV_FILE.exists():
            print(f"Falta {cfg.ENV_FILE.name}: copie {cfg.ENV_EXAMPLE.name} e preencha o provedor.")
        return 0
    if not cfg.SECRETS_FILE.exists():
        print("Rode `factory gateway init` primeiro.", file=sys.stderr)
        return 2
    if not cfg.ENV_FILE.exists():
        print(f"Falta {cfg.ENV_FILE}: copie {cfg.ENV_EXAMPLE.name} e preencha o provedor.", file=sys.stderr)
        return 2
    if args.action == "up":
        # O compose sobe também o Postgres do servidor de execuções, que precisa da senha dele.
        added = cfg.init_server_secrets(cfg.SECRETS_FILE)
        if added:
            print(f"{cfg.SECRETS_FILE.name}: acrescentado {', '.join(added)} (segredos do servidor de execuções)")
    extra = {"up": ["up", "-d"], "down": ["down"], "restart": ["up", "-d", "--force-recreate", "litellm"]}[args.action]
    return subprocess.run(compose_command(*extra)).returncode


def _secrets_message(existed: bool, added: list[str]) -> str:
    if not added:
        return "já existe, mantido sem alteração"
    return ("acrescentado " if existed else "criado com ") + ", ".join(added)


def cmd_serve(args: argparse.Namespace) -> int:
    if args.action == "init":
        existed = cfg.SECRETS_FILE.exists()
        added = cfg.init_server_secrets(cfg.SECRETS_FILE)
        print(f"{cfg.SECRETS_FILE.name}: " + _secrets_message(existed, added))
        if not cfg.REPOS_FILE.exists():
            print(f"Falta {cfg.REPOS_FILE.name}: cadastre os repositórios que o servidor pode usar (veja o README).")
        return 0
    from factory.server.startup import serve

    return serve(host=args.host)


def cmd_keycloak(args: argparse.Namespace) -> int:
    """Keycloak de desenvolvimento (perfil opcional do compose). Não mexe nos outros serviços."""
    if not cfg.SECRETS_FILE.exists() or not cfg.ENV_FILE.exists():
        print("Rode `factory gateway init`, `factory serve init` e crie o factory/.env primeiro.", file=sys.stderr)
        return 2
    cfg.init_server_secrets(cfg.SECRETS_FILE)
    extra = {"up": ["up", "-d", "--no-deps", "keycloak"], "down": ["rm", "-sf", "keycloak"]}[args.action]
    return subprocess.run(compose_command("--profile", "keycloak", *extra)).returncode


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


UI_DIST = cfg.FACTORY_DIR / "ui" / "dist"


def cmd_ui(args: argparse.Namespace) -> int:
    """Sobe a interface local (backend + SPA construída) em 127.0.0.1."""
    if not (UI_DIST / "index.html").exists():
        print(f"A interface ainda não foi construída ({UI_DIST}). Rode:\n"
              "  npm --prefix factory/ui ci\n  npm --prefix factory/ui run build", file=sys.stderr)
        return 2
    import uvicorn

    from factory.ui.app import create_app

    try:
        runs_dir = cfg.Settings.load().runs_dir
    except cfg.ConfigError:
        runs_dir = cfg.DEFAULT_RUNS_DIR
    app = create_app(langgraph_url=args.langgraph, runs_dir=runs_dir, dist_dir=UI_DIST, port=args.port, dev=args.dev)
    print(f"interface da fábrica em http://127.0.0.1:{args.port} (langgraph dev: {args.langgraph})")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="factory", description="Fábrica de software: entorno e servidor de execuções.")
    sub = p.add_subparsers(dest="command", required=True)

    g = sub.add_parser("gateway", help="prepara e controla o gateway LiteLLM da fábrica")
    g.add_argument("action", choices=["init", "up", "down", "restart"],
                   help="init: gera os segredos locais; up/down: sobe/derruba; restart: recria o LiteLLM após mudar o .env")
    g.set_defaults(func=cmd_gateway)

    s = sub.add_parser("serve", help="servidor de execuções com painel e login (substitui o langgraph dev)")
    s.add_argument("action", nargs="?", choices=["init"], help="init: gera os segredos do servidor que faltam")
    s.add_argument("--host", default=None,
                   help="endereço de escuta (padrão 127.0.0.1); outro valor expõe o servidor e exige endereço público https")
    s.set_defaults(func=cmd_serve)

    k = sub.add_parser("keycloak", help="sobe ou derruba o Keycloak de desenvolvimento, com o realm de exemplo")
    k.add_argument("action", choices=["up", "down"])
    k.set_defaults(func=cmd_keycloak)

    d = sub.add_parser("doctor", help="confere gateway, preço de cada alias e imagem do agente")
    d.set_defaults(func=cmd_doctor)

    c = sub.add_parser("cleanup", help="remove sandboxes e chaves de frentes encerradas (nunca as em pausa)")
    c.set_defaults(func=cmd_cleanup)

    u = sub.add_parser("ui", help="sobe a interface local (precisa do langgraph dev no ar e da interface construída)")
    u.add_argument("--port", type=int, default=8710)
    u.add_argument("--langgraph", default="http://127.0.0.1:2024", help="endereço da API do langgraph dev")
    u.add_argument("--dev", action="store_true", help="aceita também a origem do servidor de desenvolvimento do Vite")
    u.set_defaults(func=cmd_ui)

    t = sub.add_parser("toy-repo", help="cria uma cópia git do repositório de exemplo para usar como alvo")
    t.add_argument("dest")
    t.set_defaults(func=cmd_toy_repo)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
