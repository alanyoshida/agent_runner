"""Banco do servidor de execuções (design D5): conexões, esquema, trava de instância única e checkpointer.

Um pool só atende as tabelas próprias (`store.py`) e o `PostgresSaver` do LangGraph. As conexões do pool
são `autocommit`, como o `PostgresSaver` exige; o que precisa de transação abre uma de forma explícita.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SQL_DIR = Path(__file__).parent / "sql"
# Chave da trava consultiva do Postgres que marca a instância ativa ("orcfactory" em ASCII, truncado).
INSTANCE_LOCK_KEY = 0x6F7263666163746F
_MIGRATION_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


class DatabaseError(RuntimeError):
    pass


class InstanceActive(DatabaseError):
    """Outra instância do servidor já está ativa sobre este banco."""


def connect(database_url: str, **kwargs: Any) -> psycopg.Connection:
    return psycopg.connect(database_url, autocommit=True, row_factory=dict_row, prepare_threshold=0, **kwargs)


def open_pool(database_url: str, *, max_size: int = 20) -> ConnectionPool:
    pool = ConnectionPool(
        database_url, min_size=1, max_size=max_size, open=False,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
    )
    pool.open(wait=True, timeout=15)
    return pool


# --- esquema ------------------------------------------------------------------------------------
def migrations(sql_dir: Path = SQL_DIR) -> list[tuple[int, str, str]]:
    """Arquivos SQL numerados, em ordem: (número, nome, conteúdo)."""
    out = []
    for path in sorted(sql_dir.glob("*.sql")):
        m = _MIGRATION_NAME.match(path.name)
        if not m:
            raise DatabaseError(f"arquivo de esquema com nome fora do padrão NNN_nome.sql: {path.name}")
        out.append((int(m.group(1)), path.name, path.read_text(encoding="utf-8")))
    numbers = [n for n, _, _ in out]
    if numbers != list(range(1, len(numbers) + 1)):
        raise DatabaseError(f"a numeração dos arquivos de esquema tem lacuna ou repetição: {numbers}")
    return out


def apply_schema(conn: psycopg.Connection, sql_dir: Path = SQL_DIR) -> list[str]:
    """Aplica os arquivos de esquema pendentes numa transação só. Devolve os nomes aplicados."""
    applied: list[str] = []
    with conn.transaction():
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                     "version integer PRIMARY KEY, name text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
        conn.execute("LOCK TABLE schema_migrations IN EXCLUSIVE MODE")
        done = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
        for number, name, sql in migrations(sql_dir):
            if number in done:
                continue
            conn.execute(sql, prepare=False)  # type: ignore[arg-type]  (vários comandos por arquivo)
            conn.execute("INSERT INTO schema_migrations (version, name) VALUES (%s, %s)", (number, name))
            applied.append(name)
    return applied


def schema_version(conn: psycopg.Connection) -> int:
    row = conn.execute("SELECT coalesce(max(version), 0) AS v FROM schema_migrations").fetchone()
    return int(row["v"])


# --- instância única ----------------------------------------------------------------------------
class InstanceLock:
    """Trava consultiva de sessão: vale enquanto a conexão dedicada estiver aberta.

    Se o processo morrer, o Postgres fecha a conexão e solta a trava; não sobra trava órfã.
    """

    def __init__(self, database_url: str) -> None:
        self._conn = connect(database_url)
        row = self._conn.execute("SELECT pg_try_advisory_lock(%s) AS ok", (INSTANCE_LOCK_KEY,)).fetchone()
        if not row["ok"]:
            self._conn.close()
            raise InstanceActive("já existe uma instância ativa do servidor de execuções neste banco; "
                                 "pare a outra antes de subir esta")

    def release(self) -> None:
        if not self._conn.closed:
            self._conn.close()

    def __enter__(self) -> "InstanceLock":
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


# --- checkpointer -------------------------------------------------------------------------------
def make_checkpointer(pool: ConnectionPool):
    """`PostgresSaver` sobre o pool do servidor, com as tabelas dele criadas."""
    from langgraph.checkpoint.postgres import PostgresSaver

    saver = PostgresSaver(pool)  # type: ignore[arg-type]
    saver.setup()
    return saver
