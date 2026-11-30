"""Tarefa 1.4 (change add-declarative-flows): formato `x-in-scope` do JSON Schema ligado ao CIDR de um Run.

    uv run --project factory --with jsonschema python factory/probes/schema_scope.py
"""

from __future__ import annotations

import ipaddress
import json

from jsonschema import Draft202012Validator, FormatChecker

PLAN_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["targets"],
    "properties": {
        "targets": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "address"],
                "properties": {"id": {"type": "string"}, "address": {"type": "string", "format": "x-in-scope"}},
            },
        }
    },
}


def checker_for(scope: str) -> FormatChecker:
    net = ipaddress.ip_network(scope, strict=False)
    checker = FormatChecker()

    @checker.checks("x-in-scope", raises=ValueError)
    def in_scope(value: object) -> bool:
        if not isinstance(value, str):
            return True
        if "/" in value:
            return ipaddress.ip_network(value, strict=False).subnet_of(net)
        return ipaddress.ip_address(value) in net

    return checker


def errors(plan: dict, scope: str) -> list[dict]:
    validator = Draft202012Validator(PLAN_SCHEMA, format_checker=checker_for(scope))
    return [{"path": "/".join(str(p) for p in e.absolute_path), "message": e.message}
            for e in validator.iter_errors(plan)]


def main() -> None:
    scope = "192.168.10.0/24"
    plan = {"targets": [{"id": "t1", "address": "192.168.10.15"}, {"id": "t2", "address": "10.0.0.5"},
                        {"id": "t3", "address": "192.168.10.32/28"}, {"id": "t4", "address": "192.168.0.0/16"},
                        {"id": "t5", "address": "nao-e-ip"}]}
    print(json.dumps({"scope": scope, "errors": errors(plan, scope),
                      "sem formato (validador sem checker)": [e.message for e in
                                                               Draft202012Validator(PLAN_SCHEMA).iter_errors(plan)]},
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
