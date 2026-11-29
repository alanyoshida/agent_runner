"""Fixtures dos testes do servidor de execuções.

Os testes marcados com `postgres` precisam de um Postgres e criam um banco novo por teste:

    docker run -d --name orcfactory-test-pg -e POSTGRES_PASSWORD=teste-local -p 127.0.0.1:54329:5432 postgres:17-alpine
    FACTORY_TEST_DATABASE_URL=postgresql://postgres:teste-local@127.0.0.1:54329/postgres \
        uv run --project factory pytest factory -m postgres
"""

import os
import uuid

import pytest


@pytest.fixture
def database_url():
    """URL de um banco vazio, criado para o teste e removido no fim."""
    admin_url = os.environ.get("FACTORY_TEST_DATABASE_URL")
    if not admin_url:
        pytest.skip("defina FACTORY_TEST_DATABASE_URL para rodar os testes com Postgres")
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    name = f"teste_{uuid.uuid4().hex[:12]}"
    try:
        admin = psycopg.connect(admin_url, autocommit=True, connect_timeout=5)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres de teste fora do ar: {exc}")
    admin.execute(f'CREATE DATABASE "{name}"')
    params = {**conninfo_to_dict(admin_url), "dbname": name}
    try:
        yield make_conninfo(**params)
    finally:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()


@pytest.fixture
def pool(database_url):
    from factory.server import db

    with db.connect(database_url) as conn:
        db.apply_schema(conn)
    p = db.open_pool(database_url, max_size=8)
    yield p
    p.close()


@pytest.fixture
def store(pool):
    from factory.server.store import Store

    return Store(pool)


@pytest.fixture
def ana():
    from factory.server.store import Identity

    return Identity("id-ana", "ana", ("factory-operator",))


@pytest.fixture
def bruno():
    from factory.server.store import Identity

    return Identity("id-bruno", "bruno", ("factory-operator",))


@pytest.fixture
def issuer():
    """Emissor OIDC falso, num servidor HTTP local (ver `support.py`)."""
    from support import FakeIssuer

    fake = FakeIssuer()
    yield fake
    fake.close()


@pytest.fixture
def live(tmp_path, database_url, issuer):
    """Fábrica de servidores de teste (ver `harness.py`). Todos são parados no fim do teste."""
    import shutil

    if shutil.which("openspec") is None:
        pytest.skip("CLI openspec não instalado")
    from harness import Site

    sites = []

    def build(script=None, product=None, **overrides):
        site = Site(tmp_path, database_url, issuer, script, product, **overrides)
        sites.append(site)
        return site

    yield build
    for site in sites:
        site.down()
