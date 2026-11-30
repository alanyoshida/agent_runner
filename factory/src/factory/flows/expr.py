"""Expressões `{{ ... }}` dos templates de fluxo (design D3).

Só caminhos, sem linguagem embutida:

- `workflow.parameters.<nome>[.<caminho>]`
- `tasks.<tarefa>.outputs[.<caminho>]`, `tasks.<portão>.action`, `tasks.<portão>.fields.<campo>`,
  `tasks.<repeatUntil>.iterations`
- `<variável do forEach>[.<caminho>]`
- `loop.iteration`, a volta atual de um `repeatUntil` (começa em 1)

Num texto, um valor que não é texto vira JSON. Um texto que é só uma expressão devolve o valor como ele é
(lista, objeto, número). A condição do `repeatUntil` é um caminho que resolve para booleano, com `not`
opcional na frente.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

EXPR_RE = re.compile(r"\{\{\s*(.*?)\s*\}\}")
SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class ExprError(ValueError):
    """Expressão mal formada ou que não resolve."""


@dataclass(frozen=True)
class Ref:
    """Uma referência dentro de uma expressão: `param`, `task` ou `var` (a variável de um forEach)."""

    kind: str
    name: str
    path: tuple[str, ...]  # o que vem depois do nome
    raw: str
    negated: bool = False

    @property
    def field(self) -> str | None:
        """Para `task`: o primeiro segmento depois do nome (`outputs`, `action`, `fields`, `iterations`)."""
        return self.path[0] if self.kind == "task" and self.path else None


def _parse(body: str, *, allow_not: bool = False) -> Ref:
    raw = body
    negated = False
    if allow_not and body.startswith("not "):
        negated, body = True, body[4:].strip()
    if not body:
        raise ExprError(f"expressão vazia: {{{{ {raw} }}}}")
    segments = body.split(".")
    if any(not SEGMENT_RE.match(s) for s in segments):
        raise ExprError(f"expressão mal formada: {{{{ {raw} }}}}; use só caminhos com pontos, como tasks.plan.outputs")
    if segments[0] == "workflow":
        if len(segments) < 3 or segments[1] != "parameters":
            raise ExprError(f"expressão mal formada: {{{{ {raw} }}}}; esperado workflow.parameters.<nome>")
        return Ref("param", segments[2], tuple(segments[3:]), raw, negated)
    if segments[0] == "tasks":
        if len(segments) < 3:
            raise ExprError(f"expressão mal formada: {{{{ {raw} }}}}; esperado tasks.<tarefa>.outputs")
        return Ref("task", segments[1], tuple(segments[2:]), raw, negated)
    return Ref("var", segments[0], tuple(segments[1:]), raw, negated)


def refs(text: str) -> list[Ref]:
    """Todas as referências de um texto, na ordem em que aparecem."""
    return [_parse(m.group(1)) for m in EXPR_RE.finditer(text)]


def refs_or_errors(text: str) -> list[Ref | ExprError]:
    """Como `refs`, mas uma expressão mal formada vira um erro no lugar dela, sem esconder as outras."""
    out: list[Ref | ExprError] = []
    for m in EXPR_RE.finditer(text):
        try:
            out.append(_parse(m.group(1)))
        except ExprError as exc:
            out.append(exc)
    return out


def single(text: str, *, allow_not: bool = False) -> Ref:
    """O texto tem que ser exatamente uma expressão (itens do forEach, escopo, condição)."""
    m = EXPR_RE.fullmatch(text.strip())
    if not m:
        raise ExprError(f"esperada uma única expressão {{{{ ... }}}}, recebido: {text!r}")
    return _parse(m.group(1), allow_not=allow_not)


def lookup(ref: Ref, ctx: dict[str, Any]) -> Any:
    """Resolve uma referência no contexto `{"workflow": {"parameters": ...}, "tasks": {...}, <var>: ...}`."""
    if ref.kind == "param":
        node: Any = (ctx.get("workflow") or {}).get("parameters") or {}
        segments = (ref.name, *ref.path)
    elif ref.kind == "task":
        node = ctx.get("tasks") or {}
        segments = (ref.name, *ref.path)
    else:
        node = ctx
        segments = (ref.name, *ref.path)
    walked = []
    for seg in segments:
        walked.append(seg)
        if isinstance(node, dict) and seg in node:
            node = node[seg]
        elif isinstance(node, list) and seg.isdigit() and int(seg) < len(node):
            node = node[int(seg)]
        else:
            raise ExprError(f"{{{{ {ref.raw} }}}} não resolve: não há `{'.'.join(walked)}`")
    return node


def _as_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def render(text: str, ctx: dict[str, Any]) -> Any:
    """Substitui as expressões. Um texto que é só uma expressão devolve o valor sem converter."""
    m = EXPR_RE.fullmatch(text.strip())
    if m:
        return lookup(_parse(m.group(1)), ctx)
    return EXPR_RE.sub(lambda mm: _as_text(lookup(_parse(mm.group(1)), ctx)), text)


def render_deep(value: Any, ctx: dict[str, Any]) -> Any:
    """`render` em todos os textos de uma estrutura (contexto de um portão)."""
    if isinstance(value, str):
        return render(value, ctx)
    if isinstance(value, list):
        return [render_deep(v, ctx) for v in value]
    if isinstance(value, dict):
        return {k: render_deep(v, ctx) for k, v in value.items()}
    return value


def texts(value: Any) -> list[str]:
    """Todos os textos de uma estrutura, para conferir as expressões."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [t for v in value for t in texts(v)]
    if isinstance(value, dict):
        return [t for v in value.values() for t in texts(v)]
    return []


def condition(text: str, ctx: dict[str, Any]) -> bool:
    ref = single(text, allow_not=True)
    value = lookup(ref, ctx)
    if not isinstance(value, bool):
        raise ExprError(f"{{{{ {ref.raw} }}}} precisa resolver para verdadeiro ou falso, resolveu para {value!r}")
    return (not value) if ref.negated else value
