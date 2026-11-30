"""Catálogo de templates e agentes no banco do servidor, com versões (design D9).

- Cada gravação com conteúdo diferente do da versão atual cria a versão seguinte; conteúdo igual não cria.
- Um documento removido some das listas, mas as versões continuam no banco, para os Runs que as usaram.
- A remoção é recusada enquanto um Run sem estado final usa o documento e, para um agente, enquanto a versão
  atual de algum template o referencia.
- `bind_run` liga uma thread à versão do template e congela as versões atuais dos agentes, numa transação.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from factory.flows import model
from factory.server.store import Conflict, Identity, NotFound, StoreError

TABLES = {"FlowTemplate": "flow_templates", "Agent": "flow_agents"}
LABEL = {"FlowTemplate": "template", "Agent": "agente"}


@dataclass(frozen=True)
class Binding:
    thread_id: str
    template: str
    template_version: int
    agent_versions: dict[str, int]
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Resolved:
    """Uma versão de template com os agentes nas versões congeladas: o que um Run executa."""

    template: model.FlowTemplateDoc
    version: int
    agents: dict[str, model.AgentDoc]
    agent_versions: dict[str, int]


class Catalog:
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    # --- leitura -----------------------------------------------------------------------------------
    def _current_row(self, conn: Any, kind: str, name: str) -> dict[str, Any] | None:
        row = conn.execute(f"SELECT * FROM {TABLES[kind]} WHERE name = %s ORDER BY version DESC LIMIT 1",
                           (name,)).fetchone()
        return row if row and row["deleted_at"] is None else None

    def exists(self, kind: str, name: str) -> bool:
        with self.pool.connection() as conn:
            return self._current_row(conn, kind, name) is not None

    def list(self, kind: str) -> list[dict[str, Any]]:
        table = TABLES[kind]
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT ON (name) name, version, document, created_by, created_at, deleted_at "
                f"FROM {table} ORDER BY name, version DESC").fetchall()
        return [{"name": r["name"], "version": r["version"],
                 "description": (r["document"].get("metadata") or {}).get("description", ""),
                 "updated_by": r["created_by"], "updated_at": r["created_at"].isoformat()}
                for r in rows if r["deleted_at"] is None]

    def get(self, kind: str, name: str, version: int | None = None) -> dict[str, Any]:
        table = TABLES[kind]
        with self.pool.connection() as conn:
            current = self._current_row(conn, kind, name)
            if version is None:
                row = current
            else:
                row = conn.execute(f"SELECT * FROM {table} WHERE name = %s AND version = %s", (name, version)).fetchone()
        if row is None:
            what = f"{LABEL[kind]} `{name}`" + (f" na versão {version}" if version is not None else "")
            raise NotFound(f"{what} não existe")
        return {"name": row["name"], "version": row["version"], "document": row["document"],
                "created_by": row["created_by"], "created_at": row["created_at"].isoformat(),
                "current_version": current["version"] if current else None, "deleted": row["deleted_at"] is not None}

    def versions(self, kind: str, name: str) -> list[dict[str, Any]]:
        with self.pool.connection() as conn:
            rows = conn.execute(f"SELECT version, created_by, created_at, content_hash, deleted_at FROM {TABLES[kind]} "
                                f"WHERE name = %s ORDER BY version DESC", (name,)).fetchall()
        if not rows:
            raise NotFound(f"{LABEL[kind]} `{name}` não existe")
        return [{"version": r["version"], "created_by": r["created_by"], "created_at": r["created_at"].isoformat()}
                for r in rows]

    def document(self, kind: str, name: str, version: int) -> model.Document:
        return model.parse(self.get(kind, name, version)["document"], kind=kind)

    # --- gravação ----------------------------------------------------------------------------------
    def save(self, source: Any, who: Identity, *, kind: str | None = None) -> dict[str, Any]:
        """Valida e grava. Devolve `{kind, name, version, changed}`. Levanta `model.FlowValidationError`."""
        doc = model.parse(source, kind=kind, agent_exists=lambda n: self.exists("Agent", n))
        doc_kind, name = doc.kind, doc.metadata.name
        data, digest = model.canonical(doc), model.content_hash(doc)
        table = TABLES[doc_kind]
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{table}:{name}",))
            last = conn.execute(f"SELECT version, content_hash, deleted_at FROM {table} WHERE name = %s "
                                f"ORDER BY version DESC LIMIT 1", (name,)).fetchone()
            if last and last["deleted_at"] is None and last["content_hash"] == digest:
                return {"kind": doc_kind, "name": name, "version": last["version"], "changed": False}
            version = (last["version"] + 1) if last else 1
            conn.execute(f"INSERT INTO {table} (name, version, document, content_hash, created_by_sub, created_by) "
                         f"VALUES (%s, %s, %s, %s, %s, %s)", (name, version, Jsonb(data), digest, who.sub, who.username))
        return {"kind": doc_kind, "name": name, "version": version, "changed": True}

    def save_if_missing(self, source: Any, who: Identity) -> dict[str, Any] | None:
        """Grava só se não houver nenhuma versão com esse nome (preparação do servidor). Nunca sobrescreve."""
        doc = model.parse(source, agent_exists=lambda n: self.exists("Agent", n))
        with self.pool.connection() as conn:
            if conn.execute(f"SELECT 1 FROM {TABLES[doc.kind]} WHERE name = %s LIMIT 1", (doc.metadata.name,)).fetchone():
                return None
        return self.save(model.canonical(doc), who)

    def delete(self, kind: str, name: str, who: Identity) -> None:
        table = TABLES[kind]
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{table}:{name}",))
            if self._current_row(conn, kind, name) is None:
                raise NotFound(f"{LABEL[kind]} `{name}` não existe")
            active = conn.execute(
                "SELECT b.thread_id FROM run_bindings b JOIN threads t USING (thread_id) "
                "WHERE t.final_state IS NULL AND " + ("b.template = %s" if kind == "FlowTemplate" else "b.agent_versions ? %s"),
                (name,)).fetchall()
            if active:
                raise Conflict(f"o {LABEL[kind]} `{name}` está em uso por {len(active)} execução(ões) sem estado final")
            if kind == "Agent":
                users = [t["name"] for t in self.list("FlowTemplate")
                         if name in model.parse(self.get("FlowTemplate", t["name"])["document"]).agent_refs()]
                if users:
                    raise Conflict(f"o agente `{name}` é usado pela versão atual de: {', '.join(sorted(users))}")
            conn.execute(f"UPDATE {table} SET deleted_at = now() WHERE name = %s AND deleted_at IS NULL", (name,))

    # --- Runs --------------------------------------------------------------------------------------
    def bind_run(self, thread_id: str, template: str, version: int | None, arguments: dict[str, Any] | None) -> Binding:
        """Confere os argumentos e liga a thread à versão do template e às versões atuais dos agentes."""
        row = self.get("FlowTemplate", template, version)
        if row["deleted"]:
            raise NotFound(f"template `{template}` não existe")
        doc = model.parse(row["document"], kind="FlowTemplate")
        resolved_args = model.resolve_arguments(doc, arguments)
        refs = sorted(doc.agent_refs())
        agent_versions: dict[str, int] = {}
        with self.pool.connection() as conn, conn.transaction():
            for ref in refs:
                current = self._current_row(conn, "Agent", ref)
                if current is None:
                    raise StoreError(f"o agente `{ref}`, usado pelo template, não está cadastrado")
                agent_versions[ref] = current["version"]
            if conn.execute("SELECT 1 FROM run_bindings WHERE thread_id = %s", (thread_id,)).fetchone():
                raise Conflict("esta thread já foi iniciada")
            conn.execute("INSERT INTO run_bindings (thread_id, template, template_version, agent_versions, arguments) "
                         "VALUES (%s, %s, %s, %s, %s)",
                         (thread_id, template, row["version"], Jsonb(agent_versions), Jsonb(resolved_args)))
        return Binding(thread_id, template, row["version"], agent_versions, resolved_args)

    def binding(self, thread_id: str) -> Binding | None:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT * FROM run_bindings WHERE thread_id = %s", (thread_id,)).fetchone()
        if row is None:
            return None
        return Binding(row["thread_id"], row["template"], row["template_version"], row["agent_versions"], row["arguments"])

    def resolve(self, template: str, version: int, agent_versions: dict[str, int] | None = None) -> Resolved:
        """Template numa versão e os agentes nas versões dadas (ou nas atuais, para mostrar a estrutura)."""
        doc = self.document("FlowTemplate", template, version)
        assert isinstance(doc, model.FlowTemplateDoc)
        versions = dict(agent_versions or {})
        agents: dict[str, model.AgentDoc] = {}
        for ref in sorted(doc.agent_refs()):
            v = versions.get(ref) or self.get("Agent", ref)["version"]
            versions[ref] = v
            a = self.document("Agent", ref, v)
            assert isinstance(a, model.AgentDoc)
            agents[ref] = a
        return Resolved(doc, version, agents, versions)


# --- fluxo de exemplo --------------------------------------------------------------------------------
BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"
SEED_IDENTITY = Identity("orcstrator-builtin", "orcstrator")


def seed_builtin(catalog: Catalog, builtin_dir: Path = BUILTIN_DIR) -> list[str]:
    """Cadastra os documentos de `builtin/` que ainda não existem no catálogo (agentes antes dos templates).

    Nunca sobrescreve: um documento com qualquer versão no banco (inclusive removido) fica como está.
    Devolve os nomes cadastrados agora.
    """
    created = []
    paths = sorted(builtin_dir.glob("*.yaml"))
    agents = [p for p in paths if model.load_data(p.read_text()).get("kind") == "Agent"]
    for path in agents + [p for p in paths if p not in agents]:
        result = catalog.save_if_missing(path.read_text(), SEED_IDENTITY)
        if result is not None:
            created.append(f"{result['name']} v{result['version']}")
    return created
