"""Relatório de um Run de fluxo declarado (spec flow-execution, "Relatório do Run").

Traz o template e a versão, as versões dos agentes, os argumentos, o estado final, cada tarefa com resultado e
tempo, as decisões humanas com autor, os ramos deixados de fora, as repetições e o gasto por agente. Quando a
última tarefa do fluxo produz texto (Markdown), ele entra como o corpo do relatório.
"""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
from typing import Any


def _summarize_answer(answer: Any) -> str:
    if isinstance(answer, dict):
        main = answer.get("action") or answer.get("decisao")
        rest = {k: v for k, v in answer.items() if k not in ("action", "decisao") and v not in (None, "")}
        return f"{main}" + (f" ({json.dumps(rest, ensure_ascii=False)})" if rest else "")
    return json.dumps(answer, ensure_ascii=False)


def _ranges(ips: list[str]) -> str:
    """Endereços em intervalos contíguos: `10.0.0.3`–`10.0.0.127`, `10.0.0.200`."""
    nums = sorted({int(ipaddress.ip_address(ip)) for ip in ips})
    parts: list[str] = []
    start = prev = None
    for n in nums + [None]:
        if start is None:
            start = prev = n
            continue
        if n is not None and n == prev + 1:
            prev = n
            continue
        a, b = ipaddress.ip_address(start), ipaddress.ip_address(prev)
        parts.append(f"`{a}`" if start == prev else f"`{a}`–`{b}`")
        start = prev = n
    return ", ".join(parts)


def write_flow_report(run_dir: Path, state: dict[str, Any], resolved: Any, spend: dict[str, float]) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    doc = resolved.template
    history = state.get("historico") or []
    tasks = [h for h in history if h.get("tipo") == "tarefa"]
    decisions = [h for h in history if h.get("tipo") == "decisao"]
    left_out = [h for h in history if h.get("tipo") == "ramos_ignorados"]
    repeats = [h for h in history if h.get("tipo") == "repeticao"]
    body = None
    top = [t.name for t in doc.spec.tasks]
    for name in reversed(top):
        value = (state.get("outputs") or {}).get(name)
        if isinstance(value, str) and value.strip():
            body = value
            break

    data = {
        "run_id": state.get("run_id"), "template": doc.metadata.name, "template_version": resolved.version,
        "agentes": resolved.agent_versions, "argumentos": state.get("parameters") or {},
        "escopo_de_rede": state.get("scope"), "estado_final": state.get("estado_final"), "causa": state.get("causa") or "",
        "tarefas": tasks, "decisoes_humanas": decisions, "ramos_ignorados": left_out, "repeticoes": repeats,
        "gasto_usd": spend, "gasto_total_usd": round(sum(spend.values()), 6) if spend else 0.0,
        "registro_saida": state.get("registro_saida"),
    }
    (run_dir / "report.json").write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str))

    lines = [f"# Relatório do Run `{data['run_id']}`", "",
             f"- **Template:** `{doc.metadata.name}` v{resolved.version}",
             "- **Agentes:** " + (", ".join(f"`{a}` v{v}" for a, v in sorted(resolved.agent_versions.items())) or "nenhum"),
             "- **Argumentos:** " + (", ".join(f"`{k}` = `{v}`" for k, v in data["argumentos"].items()) or "nenhum")]
    if data["escopo_de_rede"]:
        lines.append(f"- **Escopo de rede:** `{data['escopo_de_rede']}`")
    lines.append(f"- **Estado final:** {data['estado_final']}" + (f" ({data['causa']})" if data["causa"] else ""))
    lines += ["", "## Tarefas", "", "| Tarefa | Instância | Resultado | Tempo ativo (s) | Ferramentas | Detalhe |",
              "|---|---|---|---|---|---|"]
    for t in tasks:
        detail = (t.get("detalhe") or "").replace("\n", " ").replace("|", "\\|")[:160]
        lines.append(f"| `{t['tarefa']}` | `{t['instancia']}` | {t['resultado']} | {t.get('ativo_s', 0)} | "
                     f"{t.get('ferramentas', 0)} | {detail} |")
    lines += ["", "## Decisões humanas", ""]
    if decisions:
        for d in decisions:
            lines.append(f"- {d['interrupcao']} `{d.get('tarefa', '')}`: {_summarize_answer(d.get('resposta'))} "
                         f"— por **{d.get('autor', 'local')}** em {d.get('quando', '')}")
    else:
        lines.append("- nenhuma")
    if left_out:
        lines += ["", "## Ramos deixados de fora", ""]
        for item in left_out:
            for r in item["ramos"]:
                lines.append(f"- `{item['tarefa']}`: {json.dumps(r['item'], ensure_ascii=False)} — {r['causa']}")
    if repeats:
        lines += ["", "## Repetições", ""]
        for r in repeats:
            lines.append(f"- `{r['bloco']}`: {r['voltas']} volta(s)" + (" — máximo de voltas atingido" if r["maximo_atingido"] else ""))
    record = state.get("registro_saida")
    if record is not None:
        contacted = record.get("contatados", [])
        lines += ["", "## Saída controlada", "",
                  f"- **Destinos contatados ({len(contacted)}):** " + (_ranges(contacted) or "nenhum"),
                  f"- **Destinos bloqueados ({len(record.get('bloqueados', []))}):** " + (_ranges(record.get("bloqueados", [])) or "nenhum")]
        if contacted and state.get("scope"):
            outside = [ip for ip in contacted if ipaddress.ip_address(ip) not in ipaddress.ip_network(state["scope"])]
            lines.append("- **Todos os contatados dentro do escopo:** " + ("sim" if not outside else f"não: {_ranges(outside)}"))
    lines += ["", "## Gasto por agente", "", "| Agente | US$ |", "|---|---|"]
    for agent, usd in sorted(spend.items()):
        lines.append(f"| `{agent}` | {usd:.4f} |")
    lines.append(f"| **total** | {data['gasto_total_usd']:.4f} |")
    if body:
        lines += ["", "## Resultado", "", body.strip()]
    path = run_dir / "report.md"
    path.write_text("\n".join(lines) + "\n")
    return path
