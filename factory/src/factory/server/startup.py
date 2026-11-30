"""Subida do servidor de execuções (`factory serve`): falha fechada (design D9) e montagem das peças.

Ordem: conferir a configuração, consultar o provedor OIDC, aplicar o esquema, pegar a trava de instância
única e só então abrir a porta. Qualquer problema antes disso termina o processo com uma mensagem que
nomeia o que falta; nenhuma requisição é atendida.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import replace
from typing import Any

from factory.config import LOOPBACK_HOSTS, ConfigError, ServerSettings
from factory.flows.catalog import Catalog, seed_builtin
from factory.server import db
from factory.server.agents import AgentRegistry, frente_agent
from factory.server.app import ServerContext, create_app
from factory.server.auth import Auth, AuthSetupError
from factory.server.executor import Broker, Executor
from factory.server.repos import Repos
from factory.server.store import Store

log = logging.getLogger("factory.server")


def check_settings(settings: ServerSettings) -> None:
    """Recusa a subida quando a configuração não permite um servidor autenticado. Não existe modo sem login."""
    problems = []
    for value, name, hint in (
        (settings.oidc_issuer, "FACTORY_OIDC_ISSUER", "o endereço do realm, em factory/.env"),
        (settings.oidc_client_id, "FACTORY_OIDC_CLIENT_ID", "o cliente criado no realm, em factory/.env"),
        (settings.oidc_client_secret, "FACTORY_OIDC_CLIENT_SECRET", "o segredo do cliente, em factory/.env"),
        (settings.oidc_role, "FACTORY_OIDC_ROLE", "o papel exigido dos operadores, em factory/.env"),
        (settings.database_url, "FACTORY_DB_PASSWORD", "rode `factory serve init` para gerar os segredos do servidor"),
        (settings.session_key, "FACTORY_SESSION_KEY", "rode `factory serve init` para gerar os segredos do servidor"),
    ):
        if not value:
            problems.append(f"falta {name} ({hint})")
    if not settings.public_https and not settings.public_is_loopback:
        problems.append(f"FACTORY_PUBLIC_URL é {settings.public_url!r}: fora de loopback o endereço público precisa ser "
                        "https (ponha um proxy com TLS na frente)")
    if settings.host not in LOOPBACK_HOSTS and not settings.public_https:
        problems.append(f"escutar em {settings.host!r} expõe o servidor: isso exige FACTORY_PUBLIC_URL com https")
    if settings.max_active_fronts < 1:
        problems.append("FACTORY_MAX_ACTIVE_FRONTS precisa ser pelo menos 1")
    if settings.session_ttl_s < 60:
        problems.append("FACTORY_SESSION_TTL_S precisa ser pelo menos 60")
    if problems:
        raise ConfigError("o servidor não sobe:\n  - " + "\n  - ".join(problems))


def build_context(settings: ServerSettings, *, deps: Any = None, flow_deps: Any = None, seed: bool = True) -> ServerContext:
    """Monta o servidor sobre o banco: esquema, trava, checkpointer, grafo, executor e autenticação.

    Levanta `ConfigError`, `AuthSetupError`, `db.InstanceActive` ou erro de conexão sem deixar nada aberto.
    """
    check_settings(settings)
    store_stub = Store.__new__(Store)  # a autenticação é conferida antes de tocar no banco
    auth = Auth(settings, store_stub)
    asyncio.run(auth.load())
    lock = db.InstanceLock(settings.database_url)
    try:
        with db.connect(settings.database_url) as conn:
            applied = db.apply_schema(conn)
        if applied:
            log.info("esquema aplicado: %s", ", ".join(applied))
        pool = db.open_pool(settings.database_url)
    except BaseException:
        lock.release()
        raise
    store = Store(pool)
    auth.sessions = store
    broker = Broker()
    checkpointer = db.make_checkpointer(pool)
    agent = frente_agent(checkpointer=checkpointer, deps=deps)
    catalog = Catalog(pool)
    seeded = seed_builtin(catalog) if seed else []
    if seeded:
        log.info("fluxo de exemplo cadastrado no catálogo: %s", ", ".join(seeded))
    if flow_deps is None:
        from factory.flows.deps import RealFlowDeps

        flow_deps = RealFlowDeps()
    agents = AgentRegistry({agent.agent_id: agent}, catalog=catalog, checkpointer=checkpointer, flow_deps=flow_deps)
    return ServerContext(settings=settings, store=store, auth=auth, agents=agents,
                         executor=Executor(agents, store, broker), repos=Repos(settings.repos_file), broker=broker,
                         catalog=catalog, on_shutdown=[pool.close, lock.release])


def serve(host: str | None = None, settings: ServerSettings | None = None) -> int:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = settings or ServerSettings.load()
        if host:
            settings = replace(settings, host=host)
        ctx = build_context(settings)
    except (ConfigError, AuthSetupError, db.DatabaseError) as exc:
        print(f"factory serve: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # banco fora do ar, por exemplo
        print(f"factory serve: não consegui preparar o servidor: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not settings.panel_dist.joinpath("index.html").is_file():
        log.warning("painel não construído (%s): a API funciona; veja a página inicial para construir", settings.panel_dist)
    log.info("servidor de execuções em %s (escutando em %s:%d)", settings.public_url, settings.host, settings.port)
    uvicorn.run(create_app(ctx), host=settings.host, port=settings.port, proxy_headers=True,
                forwarded_allow_ips="127.0.0.1", log_level="info")
    return 0
