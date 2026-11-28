"""Sonda da Q3: quando o agente tem dúvida, ele usa a ferramenta de pergunta ou escreve em texto?

Roda só a etapa de propose de um item deliberadamente ambíguo, em duas variantes:
- fabrica: com a instrução headless da fábrica ("pergunte só se for bloqueante, use a ferramenta");
- duvida: pede explicitamente que o agente esclareça requisitos antes de criar a change.

Perguntas pela ferramenta recebem uma resposta fixa (primeira opção) para a etapa continuar;
retomadas ficam desligadas para que uma pergunta em texto apareça como etapa incompleta.
Grava runs/evidence/q3-question-channel.json.

Uso: uv run --project spike python spike/probes/q3_question_channel.py [repeticoes]
"""

from __future__ import annotations

import json
import sys
import uuid

from orcspike import sandbox as sbx
from orcspike.checks import ChangeLocator, propose_check
from orcspike.config import FIXTURES_DIR, MODEL_ALIAS, RUNS_DIR, Settings
from orcspike.gateway import Gateway
from orcspike.item import load_item
from orcspike.run import propose_arguments
from orcspike.session import HttpOpenCodeAPI, Question, SessionDriver

ITEM = load_item(FIXTURES_DIR / "item-ambiguous.md")
ASK_FIRST = (
    "Antes de criar qualquer artefato, esclareça comigo os requisitos que estiverem ambíguos "
    "(por exemplo: quais níveis de prioridade, qual o padrão, como aparece na lista). "
    "Faça as perguntas pela ferramenta de pergunta (question) e espere as respostas."
)
VARIANTS = {
    "fabrica": propose_arguments(ITEM),
    "duvida": f"{ITEM.title}\n\n{ITEM.description}\n\nUse o nome de change `{ITEM.change_name}`.\n\n{ASK_FIRST}",
}


def scripted_human(question: Question) -> list[list[str]]:
    answers = []
    for q in question.questions:
        opts = q.get("options") or []
        answers.append([opts[0]["label"]] if opts else ["Use a opção mais simples."])
    return answers


def looks_like_question(text: str) -> bool:
    return "?" in text


def probe(variant: str, arguments: str, settings: Settings, gw: Gateway) -> dict:
    run_id = f"q3-{variant}-{uuid.uuid4().hex[:6]}"
    sb = sbx.provision(run_id, settings, gw, model=MODEL_ALIAS, runs_dir=RUNS_DIR, budget_usd=0.5)
    api = HttpOpenCodeAPI(sb.base_url, sb.auth)
    try:
        d = SessionDriver(api, sb.run_dir / "events.jsonl")
        sid = d.create_session(run_id)
        locator = ChangeLocator(sb.exec, expected=ITEM.change_name)
        result = d.run_step(
            "propose", sid, command="opsx-propose", arguments=arguments,
            check=propose_check(sb.exec, locator), timeout_active_s=settings.propose_timeout_s,
            answerer=scripted_human, max_resumes=0,
        )
        texts = []
        roles = {}
        for line in (sb.run_dir / "events.jsonl").read_text().splitlines():
            e = json.loads(line)["event"]
            p = e.get("properties", {})
            if e["type"] == "message.updated":
                roles[p["info"]["id"]] = p["info"].get("role")
            if e["type"] == "message.part.updated" and p["part"].get("type") == "text" and roles.get(p["part"].get("messageID")) == "assistant":
                texts.append(p["part"]["text"])
        text_questions = sorted({t for t in texts if looks_like_question(t)})
        return {
            "run_id": run_id,
            "variant": variant,
            "outcome": result.outcome.value,
            "detail": result.detail[:300],
            "question_tool_calls": len(result.questions),
            "questions": result.questions,
            "assistant_texts_with_question_mark": [t[:400] for t in text_questions],
            "last_message": result.last_message[:600],
            "change": locator.found,
            "active_s": round(result.active_s, 1),
            "tool_calls": result.tool_calls,
            "cost_usd": gw.settled_spend(sb.key.key).spend_usd,
        }
    finally:
        api.close()
        sbx.remove(sb, gw)


def main() -> None:
    reps = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    settings = Settings.load()
    gw = Gateway(settings.litellm_url, settings.litellm_master_key)
    results = []
    try:
        for variant, arguments in VARIANTS.items():
            for _ in range(reps):
                r = probe(variant, arguments, settings, gw)
                results.append(r)
                print(json.dumps({k: r[k] for k in ("run_id", "outcome", "question_tool_calls", "change", "active_s", "cost_usd")}, ensure_ascii=False))
    finally:
        gw.close()
        out = RUNS_DIR / "evidence"
        out.mkdir(parents=True, exist_ok=True)
        (out / "q3-question-channel.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
