"""Chat por agente (design D6): três fontes de conversa num formato comum.

Ordem de preferência:
1. sandbox vivo: histórico da sessão no OpenCode (a senha fica no backend, lida do `sandbox.json`);
2. transcrição gravada no fim da frente: `runs/<id>/sessoes/<agente>.json`;
3. reconstrução do `events.jsonl` (frentes antigas, sem transcrição).

Formato comum: [{"id", "papel", "partes": [{"tipo": "texto"|"ferramenta"|"pergunta", ...}]}].
Nada de credencial entra no resultado: as mensagens são remontadas campo a campo.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from factory import sandbox as sbx

_events_cache: dict[str, tuple[float, int, dict[str, Any]]] = {}


# --- normalização -------------------------------------------------------------------------------
def _tool_summary(part: dict[str, Any]) -> str:
    st = part.get("state") or {}
    inp = st.get("input") or {}
    for key in ("command", "filePath", "path", "pattern", "url", "description"):
        if isinstance(inp.get(key), str):
            return inp[key][:300]
    return (st.get("title") or "")[:300]


def normalize_part(part: dict[str, Any]) -> dict[str, Any] | None:
    ptype = part.get("type")
    if ptype == "text" and (part.get("text") or "").strip():
        return {"tipo": "texto", "texto": part["text"]}
    if ptype == "tool":
        st = part.get("state") or {}
        if part.get("tool") == "question":
            qs = (st.get("input") or {}).get("questions") or []
            return {"tipo": "pergunta", "perguntas": [
                {"pergunta": q.get("question", ""), "opcoes": [o.get("label", "") for o in q.get("options") or []]} for q in qs]}
        out = {"tipo": "ferramenta", "ferramenta": part.get("tool", "?"), "estado": st.get("status", ""),
               "resumo": _tool_summary(part)}
        if st.get("status") == "error":
            out["erro"] = str(st.get("error", ""))[:500]
        return out
    return None  # raciocínio, step-start/finish, arquivos: fora do chat


def normalize_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for m in messages:
        info = m.get("info") or {}
        parts = [p for p in (normalize_part(x) for x in m.get("parts") or []) if p]
        if parts:
            out.append({"id": info.get("id", ""), "papel": info.get("role", ""), "partes": parts})
    return out


# --- events.jsonl ---------------------------------------------------------------------------------
def _parse_events(path: Path) -> dict[str, Any]:
    """{"sessions": {sid: {"messages": {mid: role}, "parts": {pid: part}, "order": [pid]}}, "review_sessions": [sid]}"""
    st = path.stat()
    cached = _events_cache.get(str(path))
    if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
        return cached[2]
    sessions: dict[str, Any] = {}
    review: list[str] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            ev = rec.get("event") or {}
            props = ev.get("properties") or {}
            info = props.get("info") or {}
            part = props.get("part") or {}
            sid = props.get("sessionID") or info.get("sessionID") or part.get("sessionID")
            if not sid:
                continue
            if rec.get("step") == "revisao" and sid not in review:
                review.append(sid)
            s = sessions.setdefault(sid, {"messages": {}, "parts": {}, "order": []})
            if ev.get("type") == "message.updated" and info.get("id"):
                s["messages"][info["id"]] = info.get("role", "")
            elif ev.get("type") == "message.part.updated" and part.get("id"):
                if part["id"] not in s["parts"]:
                    s["order"].append(part["id"])
                s["parts"][part["id"]] = part  # fica a última versão de cada parte
    data = {"sessions": sessions, "review_sessions": review}
    _events_cache[str(path)] = (st.st_mtime, st.st_size, data)
    return data


def messages_from_events(path: Path, session_id: str) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    s = _parse_events(path)["sessions"].get(session_id)
    if not s:
        return []
    by_msg: dict[str, list[dict[str, Any]]] = {}
    for pid in s["order"]:
        part = s["parts"][pid]
        by_msg.setdefault(part.get("messageID", ""), []).append(part)
    msgs = [{"info": {"id": mid, "role": s["messages"].get(mid, "assistant")}, "parts": parts}
            for mid, parts in sorted(by_msg.items())]
    return msgs


# --- sessões e fontes ---------------------------------------------------------------------------
def reviewer_sessions(values: dict[str, Any], run_dir: Path) -> dict[int, str]:
    """{volta: sessão} do Revisor; frentes antigas (sem `sessoes_revisor`) saem do events.jsonl."""
    found = {int(s["volta"]): s["sessao"] for s in values.get("sessoes_revisor") or []}
    if found:
        return found
    events = run_dir / "events.jsonl"
    if events.exists():
        return {i: sid for i, sid in enumerate(_parse_events(events)["review_sessions"], start=1)}
    if values.get("sessao_revisor"):
        return {int(values.get("volta_revisao") or 1): values["sessao_revisor"]}
    return {}


def session_chat(run_dir: Path, name: str, session_id: str) -> dict[str, Any]:
    """Conversa de uma sessão, da melhor fonte disponível."""
    info = sbx.read_info(run_dir)
    if info is not None:
        try:
            return {"fonte": "sandbox", "mensagens": normalize_messages(sbx.session_messages(info, session_id, timeout=5))}
        except Exception:
            pass  # sandbox parado ou fora do ar: cai para as fontes gravadas
    transcript = run_dir / "sessoes" / f"{name}.json"
    if transcript.exists():
        data = json.loads(transcript.read_text())
        return {"fonte": "transcricao", "mensagens": normalize_messages(data.get("mensagens") or [])}
    return {"fonte": "eventos", "mensagens": normalize_messages(messages_from_events(run_dir / "events.jsonl", session_id))}


def product_chat(values: dict[str, Any]) -> dict[str, Any]:
    """O Agente de Produto não tem sessão: o chat dele vem do estado da frente."""
    em_curso = []
    if values.get("pergunta") and values.get("respostas_produto"):
        for q, a in zip(values["pergunta"].get("questions") or [], values["respostas_produto"]):
            em_curso.append({"pergunta": q.get("question", ""), "acao": a.get("action"), "resposta": a.get("answer"),
                             "fonte": a.get("source"), "citacao": a.get("citation"), "motivo": a.get("reason")})
    return {
        "fonte": "estado",
        "perguntas": [{"etapa": r.get("etapa"), **q} for r in values.get("perguntas_registro") or []
                      for q in r.get("perguntas") or []],
        "em_curso": em_curso,
        "prerevisao": values.get("prerevisao") or None,
    }
