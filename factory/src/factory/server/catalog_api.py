"""Rotas do catálogo de fluxos (change add-declarative-flows, spec flow-catalog).

Todas ficam sob `/api/catalog` e passam pela mesma identidade e pelo mesmo papel das demais rotas do servidor
(o middleware de identidade cobre o prefixo `/api`). Cada gravação registra quem gravou.

- `GET  /api/catalog/schema`                       JSON Schema dos documentos
- `GET  /api/catalog/cidr?value=…`               endereços e exclusões de um CIDR
- `GET  /api/catalog/{templates|agents}`            lista, com a versão atual
- `POST /api/catalog/{templates|agents}`            grava YAML ou JSON (corpo cru, ou `{"yaml": ...}`, ou `{"document": ...}`)
- `GET  /api/catalog/{coll}/{nome}[?version=N]`     documento, YAML e versões
- `GET  /api/catalog/{coll}/{nome}/versions`        histórico de versões com o autor
- `GET  /api/catalog/{coll}/{nome}/export[?version=N]`  YAML para baixar
- `DELETE /api/catalog/{coll}/{nome}`               remoção (recusada se em uso)
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse

from factory.flows import model
from factory.server.auth import identity_of

COLLECTIONS = {"templates": "FlowTemplate", "agents": "Agent"}


def validation_error(exc: model.FlowValidationError) -> JSONResponse:
    return JSONResponse({"type": "error", "id": None, "error": "invalid_argument",
                         "message": "documento recusado: " + "; ".join(e["message"] for e in exc.errors[:3]),
                         "errors": exc.errors}, status_code=400)


def catalog_routes(app: FastAPI, ctx: Any) -> None:
    from factory.server.app import ApiError

    def kind_of(coll: str) -> str:
        if coll not in COLLECTIONS:
            raise ApiError("not_found", f"coleção desconhecida: {coll} (use templates ou agents)")
        return COLLECTIONS[coll]

    def version_of(request: Request) -> int | None:
        raw = request.query_params.get("version")
        if raw is None or raw == "":
            return None
        if not raw.isdigit() or int(raw) < 1:
            raise ApiError("invalid_argument", "`version` precisa ser um número a partir de 1")
        return int(raw)

    async def body_source(request: Request) -> Any:
        raw = await request.body()
        if not raw.strip():
            raise ApiError("invalid_argument", "envie o documento em YAML ou JSON no corpo da requisição")
        ctype = request.headers.get("content-type", "")
        if "json" in ctype:
            try:
                data = json.loads(raw)
            except ValueError as exc:
                raise ApiError("invalid_argument", f"JSON inválido: {exc}") from None
            if isinstance(data, dict) and set(data) == {"yaml"} and isinstance(data["yaml"], str):
                return data["yaml"]
            if isinstance(data, dict) and set(data) == {"document"}:
                return data["document"]
            return data
        return raw.decode("utf-8", errors="replace")

    @app.get("/api/catalog/schema")
    def schema() -> dict[str, Any]:
        return {"apiVersion": model.API_VERSION, "schemas": model.document_schemas()}

    @app.get("/api/catalog/cidr")
    def cidr(request: Request) -> dict[str, Any]:
        """Quantos endereços um CIDR cobre e o que fica excluído dentro dele (formulário de início e portão)."""
        from factory.flows import egress

        try:
            value = model.coerce_value("cidr", request.query_params.get("value") or "")
        except ValueError as exc:
            raise ApiError("invalid_argument", str(exc)) from None
        deps = getattr(ctx.agents, "flow_deps", None)
        lab = tuple(getattr(getattr(deps, "settings", None), "flow_lab_networks", ()) or ())
        return egress.summary(value, lab)

    @app.get("/api/catalog/{coll}")
    def list_documents(coll: str) -> list[dict[str, Any]]:
        return ctx.catalog.list(kind_of(coll))

    @app.post("/api/catalog/{coll}")
    async def save(coll: str, request: Request) -> Any:
        kind = kind_of(coll)
        source = await body_source(request)
        who = identity_of(request)
        try:
            result = await run_in_threadpool(ctx.catalog.save, source, who, kind=kind)
        except model.FlowValidationError as exc:
            return validation_error(exc)
        return result

    @app.get("/api/catalog/{coll}/{name}")
    def get_document(coll: str, name: str, request: Request) -> dict[str, Any]:
        kind = kind_of(coll)
        row = ctx.catalog.get(kind, name, version_of(request))
        return {**row, "yaml": model.to_yaml(row["document"]), "versions": ctx.catalog.versions(kind, name)}

    @app.get("/api/catalog/{coll}/{name}/versions")
    def versions(coll: str, name: str) -> list[dict[str, Any]]:
        return ctx.catalog.versions(kind_of(coll), name)

    @app.get("/api/catalog/{coll}/{name}/export")
    def export(coll: str, name: str, request: Request) -> PlainTextResponse:
        row = ctx.catalog.get(kind_of(coll), name, version_of(request))
        return PlainTextResponse(model.to_yaml(row["document"]), media_type="application/yaml; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}-v{row["version"]}.yaml"'})

    @app.delete("/api/catalog/{coll}/{name}")
    def delete(coll: str, name: str, request: Request) -> dict[str, Any]:
        ctx.catalog.delete(kind_of(coll), name, identity_of(request))
        return {"name": name, "deleted": True}
