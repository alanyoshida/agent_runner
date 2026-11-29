"""Relatório de uma frente (report.md e report.json na pasta da execução)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def build_report(state: dict[str, Any], spend: dict[str, float]) -> dict[str, Any]:
    history = state.get("historico") or []
    steps = [h for h in history if h.get("tipo") == "etapa"]
    commits = [h for h in history if h.get("tipo") == "commit"]
    reviews = [h for h in history if h.get("tipo") == "revisao"]
    trivial = [h for h in history if h.get("tipo") == "trivial"]
    decisions = [h for h in history if h.get("tipo") == "decisao"]
    return {
        "run_id": state.get("run_id"),
        "estado_final": state.get("estado_final"),
        "causa": state.get("causa", ""),
        "item": state.get("item_dados") or {},
        "repositorio": state.get("repo") or state.get("repositorio"),
        "branch": state.get("branch"),
        "change": state.get("change"),
        "entrega": state.get("entrega") or {},
        "etapas": steps,
        "commits": commits,
        "perguntas": state.get("perguntas_registro") or [],
        "prerevisao": state.get("prerevisao") or {},
        "revisoes": reviews,
        "correcoes_triviais": trivial,
        "decisoes_humanas": decisions,
        "transcricoes": state.get("transcricoes") or {},
        "gasto_usd": spend,
        "gasto_total_usd": round(sum(spend.values()), 6),
    }


def _tokens(t: dict[str, int] | None) -> str:
    t = t or {}
    return f"{t.get('input', 0)}/{t.get('output', 0)}/{t.get('cache_read', 0)}"


def to_markdown(r: dict[str, Any]) -> str:
    item = r.get("item") or {}
    lines = [
        f"# Frente {r.get('run_id')}",
        "",
        f"- **Estado final:** {r.get('estado_final')}" + (f": {r['causa']}" if r.get("causa") else ""),
        f"- **Item:** {item.get('title', '?')} (`{item.get('id', '?')}`)",
        f"- **Repositório:** {r.get('repositorio')}",
        f"- **Change:** {r.get('change') or '-'}",
        f"- **Branch:** {r.get('branch') or '-'}" + (f" ({r['entrega'].get('detalhe')})" if r.get("entrega") else ""),
        f"- **Gasto:** US$ {r.get('gasto_total_usd', 0):.4f} ("
        + ", ".join(f"{k}: US$ {v:.4f}" for k, v in (r.get("gasto_usd") or {}).items()) + ")",
        "",
        "## Etapas",
        "",
        "| Etapa | Resultado | Ativo (s) | Ferramentas | Retomadas | Tokens in/out/cache | Detalhe |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in r.get("etapas", []):
        detail = (s.get("detalhe") or "").replace("\n", " ").replace("|", "/")[:120]
        lines.append(f"| {s.get('etapa')} | {s.get('resultado')} | {s.get('ativo_s', 0):.0f} | {s.get('ferramentas', 0)} | "
                     f"{s.get('retomadas', 0)} | {_tokens(s.get('tokens'))} | {detail} |")
    lines += ["", "## Commits", ""]
    lines += [f"- `{c.get('commit')}` {c.get('etapa')}" for c in r.get("commits", [])] or ["- nenhum"]
    lines += ["", "## Perguntas", ""]
    if not r.get("perguntas"):
        lines.append("- nenhuma")
    for p in r.get("perguntas", []):
        for q in p.get("perguntas", []):
            origem = q.get("origem")
            fonte = f" (fonte: {q['fonte']}: “{q.get('citacao', '')}”)" if q.get("fonte") else ""
            lines.append(f"- **{q.get('pergunta')}** → {', '.join(q.get('resposta') or [])} [{origem}]{fonte}")
    pre = r.get("prerevisao") or {}
    if pre:
        lines += ["", "## Pré-revisão do Agente de Produto", "", f"- Veredito: {pre.get('verdict')}"
                  + (f" ({pre.get('cause')})" if pre.get("cause") else "")]
        lines += [f"- {d.get('tipo')}: {d.get('trecho')}" for d in pre.get("divergences", [])]
    lines += ["", "## Revisão", ""]
    if not r.get("revisoes"):
        lines.append("- não houve")
    for v in r.get("revisoes", []):
        lines.append(f"- Volta {v.get('volta')}: {v.get('resultado')}" + (f" — aviso: {v['aviso']}" if v.get("aviso") else ""))
        for f in v.get("achados", []):
            lines.append(f"  - [{f.get('severity')}] {f.get('file')}: {f.get('description')}")
    for t in r.get("correcoes_triviais", []):
        lines.append(f"- Correção trivial: {t.get('status')}" + (f" ({t.get('detail')})" if t.get("detail") else ""))
    tr = r.get("transcricoes") or {}
    if tr:
        lines += ["", "## Transcrições das sessões", ""]
        lines += [f"- gravada: `sessoes/{n}.json`" for n in tr.get("gravadas", [])]
        lines += [f"- não gravada: {n} ({e})" for n, e in (tr.get("falhas") or {}).items()]
    if r.get("decisoes_humanas"):
        lines += ["", "## Decisões humanas", ""]
        lines += [f"- {d.get('interrupcao')}: {json.dumps(d.get('resposta'), ensure_ascii=False)}"
                  f" — por **{d.get('autor') or 'local'}**" + (f", em {d['quando']}" if d.get("quando") else "")
                  for d in r["decisoes_humanas"]]
    return "\n".join(lines) + "\n"


def write_report(run_dir: Path, state: dict[str, Any], spend: dict[str, float]) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    report = build_report(state, spend)
    (run_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    path = run_dir / "report.md"
    path.write_text(to_markdown(report))
    return path
