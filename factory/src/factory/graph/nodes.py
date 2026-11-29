"""Nós do grafo da frente (design D2–D10).

Regras que valem para todos:
- Nós `humano_*` só montam a interrupção e validam a resposta: o LangGraph reexecuta o nó inteiro ao
  retomar, então eles não têm efeito externo. Resposta inválida volta a interromper com o motivo.
- Efeito externo (enviar, responder, commitar, entregar) fica em nó próprio e é idempotente: envios
  têm chave única (o driver não reenvia), respostas só vão se a pergunta ainda está pendente, commit
  sem alteração não commita, entrega recusa branch existente.
- O roteamento depois de uma decisão humana usa o campo `proximo`.
- Toda interrupção traz `acoes`: as respostas aceitas em forma de formulário (ver `README.md`).
- Toda decisão humana grava `autor` e `quando` no histórico. O autor vem de `configurable.operador`,
  preenchido pelo servidor de execuções; sem ele (no `langgraph dev`), é "local".
"""

from __future__ import annotations

import functools
import json
import re
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from langgraph.config import get_stream_writer
from langgraph.types import interrupt

from factory import gitops
from factory import sandbox as sbx
from factory import stops
from factory.checks import ChangeLocator, RepoConfigError, active_changes, apply_check, load_repo_config, propose_check
from factory.graph.deps import Deps
from factory.item import ItemError, RoadmapItem, parse_item
from factory.product import format_decisions
from factory.report import write_report
from factory.review import (
    MAX_ROUNDS,
    REVIEW_RETRY_TEXT,
    TOOLS_OFF,
    Verdict,
    VerdictError,
    findings_prompt,
    guard_reviewer_edits,
    parse_verdict,
    review_prompt,
    run_trivial_fixes,
)
from factory.session import RESUME_TEXT, CheckResult, DriverError, Outcome, StepCounters

PROPOSE_LIKE = ("propose", "ajuste")
FINAL_READY, FINAL_ABANDONED, FINAL_FAILED = "pronta para integrar", "abandonada", "falha"

DEV_PREAMBLE = """Você é o desenvolvedor de uma fábrica de software e trabalha sem uma pessoa no terminal.
Regras desta frente:
- Dúvidas de REQUISITO (comportamento, escopo, regra de negócio) que o item e o resumo de decisões abaixo não
  respondem: pergunte com a ferramenta de pergunta (question). Junte todas as dúvidas numa única chamada,
  com opções e a sua recomendação. Não escreva a pergunta em texto para parar.
- Dúvidas TÉCNICAS (estrutura do código, nomes, bibliotecas): decida você e registre a decisão no design.md.
- Não arquive a change."""

REVIEW_AUTO_ANSWER = "Não há uma pessoa disponível na revisão. Decida com o que está no repositório e registre no veredito."


# --- utilitários ----------------------------------------------------------------------------------
def make_run_id(config: dict[str, Any] | None) -> str:
    thread = str(((config or {}).get("configurable") or {}).get("thread_id") or "")
    slug = re.sub(r"[^a-z0-9]", "", thread.lower())[:8] or f"{int(time.time()):x}"
    return f"f{time.strftime('%Y%m%d')}-{slug}"


def _configurable(config: dict[str, Any] | None) -> dict[str, Any]:
    return (config or {}).get("configurable") or {}


def should_stop_for(config: dict[str, Any] | None) -> Callable[[], bool]:
    """Consulta do pedido de parada da thread desta execução (sempre False fora do servidor de execuções)."""
    return stops.checker(str(_configurable(config).get("thread_id") or ""))


LOCAL_AUTHOR = "local"


def authorship(config: dict[str, Any] | None) -> dict[str, str]:
    """Quem decidiu e quando. `configurable.operador` é o nome de usuário ou {"usuario", "sub"}."""
    operator = _configurable(config).get("operador")
    out: dict[str, str] = {}
    if isinstance(operator, dict):
        out["autor"] = str(operator.get("usuario") or operator.get("sub") or LOCAL_AUTHOR)
        if operator.get("sub"):
            out["autor_id"] = str(operator["sub"])
    else:
        out["autor"] = str(operator or LOCAL_AUTHOR)
    out["quando"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return out


def _decision_entry(kind: str, answer: Any, config: dict[str, Any] | None) -> dict[str, Any]:
    return {"tipo": "decisao", "interrupcao": kind, "resposta": answer, **authorship(config)}


# --- ações das interrupções (formulário) -----------------------------------------------------------
def action(action_id: str, label: str, fields: list[dict[str, Any]] | None = None, *,
           response: dict[str, Any] | None = None, fields_in: str | None = None) -> dict[str, Any]:
    """Uma resposta aceita, em forma de formulário.

    A resposta que o nó valida é `resposta` mais os campos preenchidos: cada campo sob o próprio nome ou,
    quando há `campos_em`, todos numa lista sob essa chave, na ordem, cada valor como lista de textos.
    """
    out: dict[str, Any] = {"id": action_id, "rotulo": label, "resposta": response or {}, "campos": fields or []}
    if fields_in:
        out["campos_em"] = fields_in
    return out


def text_field(name: str, label: str, *, required: bool) -> dict[str, Any]:
    return {"nome": name, "rotulo": label, "tipo": "texto", "obrigatorio": required}


def decision_actions(spec: list[tuple[str, str, bool | None, str]]) -> list[dict[str, Any]]:
    """Ações de uma decisão: (id, rótulo, orientação obrigatória | None se não aceita, rótulo da orientação)."""
    return [action(i, label, [] if required is None else [text_field("orientacao", hint, required=required)],
                   response={"decisao": i}) for i, label, required, hint in spec]


def question_field(number: int, question: dict[str, Any]) -> dict[str, Any]:
    options = [o.get("label") for o in question.get("options") or []]
    free_text = question.get("custom", True) is not False
    kind = "multipla" if question.get("multiple") and options else ("escolha" if options else "texto")
    out = {"nome": f"pergunta_{number}", "rotulo": question.get("question", ""), "tipo": kind, "obrigatorio": True,
           "texto_livre": free_text}
    if options:
        out["opcoes"] = options
    return out


def propose_arguments(item: RoadmapItem, summary: str) -> str:
    return (
        f"{DEV_PREAMBLE}\n\n## Item do roadmap ({item.id})\n\n### {item.title}\n\n{item.description}\n\n"
        f"## Resumo de decisões do explore\n\n{summary.strip() or '(vazio: use só o item)'}"
    )


def _writer() -> Callable[[dict[str, Any]], None]:
    try:
        return get_stream_writer()
    except Exception:  # fora de uma execução do grafo
        return lambda _: None


def _item(state: dict[str, Any]) -> RoadmapItem:
    d = state["item_dados"]
    return RoadmapItem(id=d["id"], title=d["title"], description=d["description"])


def _decisions(state: dict[str, Any]) -> str:
    """Decisões humanas já tomadas na frente: respostas a perguntas escaladas e orientações de ajuste."""
    guidance = [h["resposta"].get("orientacao", "") for h in state.get("historico") or []
                if h.get("tipo") == "decisao" and h.get("interrupcao") == "aprovacao_specs"
                and isinstance(h.get("resposta"), dict) and h["resposta"].get("decisao") == "ajustar"]
    return format_decisions(state.get("perguntas_registro") or [], guidance)


def ask(payload: dict[str, Any], validate: Callable[[Any], tuple[bool, Any]]) -> Any:
    """Interrompe até receber uma resposta válida. `validate` devolve (True, valor) ou (False, motivo)."""
    reason = None
    while True:
        p = dict(payload)
        if reason:
            p["resposta_recusada"] = reason
        ok, value = validate(interrupt(p))
        if ok:
            return value
        reason = value


def _decision(resp: Any, allowed: dict[str, bool]) -> tuple[bool, Any]:
    """Valida {"decisao": ..., "orientacao": ...}; `allowed` diz se a orientação é obrigatória."""
    if not isinstance(resp, dict) or resp.get("decisao") not in allowed:
        return False, f"responda com {{\"decisao\": ...}}, sendo decisao uma de: {', '.join(allowed)}"
    guidance = str(resp.get("orientacao") or "").strip()
    if allowed[resp["decisao"]] and not guidance:
        return False, f"a decisão {resp['decisao']!r} precisa de uma orientação em texto"
    return True, {"decisao": resp["decisao"], "orientacao": guidance}


def _check_for(etapa: str, sandbox: Any, state: dict[str, Any]) -> tuple[Callable[[], CheckResult], ChangeLocator]:
    run = sandbox.exec
    locator = ChangeLocator(run, baseline=list(state.get("mudancas_base") or []), found=state.get("change"))
    if etapa in PROPOSE_LIKE:
        return propose_check(run, locator), locator
    try:
        test_cmd = load_repo_config(sandbox.workspace).test_cmd
    except RepoConfigError as exc:
        message = str(exc)
        return (lambda: CheckResult(False, message)), locator
    return apply_check(run, locator, test_cmd=test_cmd), locator


def _step_entry(etapa: str, outcome: str, detail: str, counters: StepCounters) -> dict[str, Any]:
    return {"tipo": "etapa", "etapa": etapa, "resultado": outcome, "detalhe": detail[:2000],
            "ativo_s": round(counters.active_s, 1), "ferramentas": counters.tool_calls,
            "retomadas": counters.resumes, "tokens": dict(counters.tokens)}


def _failure(etapa: str, outcome: str, detail: str) -> dict[str, Any]:
    return {"etapa": etapa, "resultado": outcome, "detalhe": detail[:2000],
            "orcamento_esgotado": "budget" in detail.lower() or "orçamento" in detail.lower()}


def guarded(etapa_of: Callable[[dict[str, Any]], str]):
    """Converte falhas de infraestrutura num resultado da frente, em vez de derrubar a execução.

    Sandbox perdido termina a frente em "falha" (o último commit conferido fica no workspace).
    Erro de comunicação com o servidor do agente vira falha de etapa, que pede decisão humana.
    """

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(state, *a, **kw):
            try:
                return fn(state, *a, **kw)
            except sbx.SandboxLost as exc:
                return {"estado_final": FINAL_FAILED, "causa": f"sandbox perdido: {exc}"}
            except (DriverError, sbx.SandboxError, OSError) as exc:
                etapa = etapa_of(state)
                return {"falha": _failure(etapa, "erro", f"{type(exc).__name__}: {exc}"),
                        "historico": [{"tipo": "etapa", "etapa": etapa, "resultado": "erro", "detalhe": str(exc)[:500]}]}

        return wrapper

    return deco


# --- nós ----------------------------------------------------------------------------------------
def make_nodes(deps: Deps) -> dict[str, Callable]:
    settings = lambda: deps.settings  # noqa: E731  (carregadas só quando a frente roda)
    etapa_of = lambda s: s.get("etapa", "?")  # noqa: E731

    def validar_entrada(state, config=None):
        run_id = state.get("run_id") or make_run_id(config)
        run_dir = (settings().runs_dir / run_id).resolve()
        base = {"run_id": run_id, "run_dir": str(run_dir), "branch": f"factory/{run_id}", "provisionado": False}
        try:
            item = parse_item(state.get("item") or "")
        except ItemError as exc:
            return {**base, "estado_final": FINAL_FAILED, "causa": f"item inválido: {exc}"}
        raw_repo = (state.get("repositorio") or "").strip()
        problem = gitops.validate_target(Path(raw_repo)) if raw_repo else "repositório não informado"
        if problem:
            return {**base, "estado_final": FINAL_FAILED, "causa": problem}
        return {**base, "item_dados": asdict(item), "repo": str(Path(raw_repo).expanduser().resolve())}

    def provisionar(state):
        run_id = state["run_id"]
        try:
            deps.provision(run_id, Path(state["repo"]))
        except sbx.SandboxError as exc:
            return {"estado_final": FINAL_FAILED, "causa": f"provisionamento: {exc}", "provisionado": True}
        with deps.open(run_id) as (sb, drv):
            baseline = active_changes(sb.exec)
            session = drv.create_session(f"frente {run_id}: Dev")
            workspace = str(sb.workspace)
        return {"provisionado": True, "workspace": workspace, "mudancas_base": baseline, "sessao_dev": session,
                "etapa": "propose", "envios": 0, "volta_revisao": 0,
                "historico": [{"tipo": "provisionamento", "run_id": run_id, "mudancas_base": baseline}]}

    @guarded(etapa_of)
    def dev_preparar(state):
        run_id, etapa = state["run_id"], state["etapa"]
        n = int(state.get("envios") or 0) + 1
        guidance = state.get("orientacao") or ""
        change = state.get("change") or ""
        with deps.open(run_id) as (_, drv):
            if state.get("falha"):
                text = RESUME_TEXT + (f"\n\nOrientação da pessoa responsável: {guidance}" if guidance else "")
            elif etapa == "propose":
                text = drv.expand_command("opsx-propose", propose_arguments(_item(state), state.get("resumo_decisoes") or ""))
            elif etapa == "ajuste":
                text = (f"A pessoa responsável revisou a change `{change}` e pediu ajustes antes de aprovar:\n\n{guidance}\n\n"
                        "Atualize os artefatos de planejamento (proposal, specs, design, tasks) para refletir isso e deixe a "
                        "change válida (`openspec validate`). Não implemente nada ainda.")
            elif etapa == "apply":
                text = drv.expand_command("opsx-apply", change)
            elif etapa == "correcao":
                verdict = Verdict.from_dict((state.get("achados") or {})["veredito"])
                text = findings_prompt(verdict, int(state.get("volta_revisao") or 0), guidance)
            else:
                raise ValueError(f"etapa desconhecida: {etapa}")
        return {"envios": n, "envio": {"chave": f"{run_id}:{etapa}:{n}", "texto": text},
                "contadores": {}, "falha": None, "orientacao": "", "pergunta": None}

    @guarded(etapa_of)
    def dev_enviar(state):
        with deps.open(state["run_id"]) as (_, drv):
            drv.send(state["sessao_dev"], state["envio"]["chave"], state["envio"]["texto"])
        return {}

    @guarded(etapa_of)
    def dev_acompanhar(state, config=None):
        run_id, etapa = state["run_id"], state["etapa"]
        s = settings()
        timeout = s.propose_timeout_s if etapa in PROPOSE_LIKE else s.apply_timeout_s
        with deps.open(run_id, progress=_writer()) as (sb, drv):
            check, locator = _check_for(etapa, sb, state)
            result = drv.run(etapa, state["sessao_dev"], send_key=state["envio"]["chave"], check=check,
                             timeout_active_s=timeout, counters=StepCounters.from_dict(state.get("contadores")),
                             max_resumes=s.max_resumes, should_stop=should_stop_for(config))
        update: dict[str, Any] = {"contadores": result.counters.to_dict(), "resultado_etapa": result.to_dict(),
                                  "gasto": deps.spend(run_id)}
        if result.outcome is Outcome.QUESTION:
            update["pergunta"] = {"request_id": result.question.request_id, "questions": result.question.questions}
            return update
        update["historico"] = [_step_entry(etapa, result.outcome.value, result.detail, result.counters)]
        if result.outcome is Outcome.COMPLETED:
            update["change"] = locator.found or state.get("change")
        else:
            update["falha"] = _failure(etapa, result.outcome.value, result.detail)
        return update

    def commit(state):
        ws, etapa = Path(state["workspace"]), state["etapa"]
        sha = gitops.commit_step(ws, etapa, state.get("change"))
        return {"historico": [{"tipo": "commit", "etapa": etapa, "commit": sha or gitops.head(ws), "novo": bool(sha)}]}

    def produto_responder(state):
        answers = deps.product(state["run_id"]).answer_questions(
            _item(state), state.get("resumo_decisoes") or "", state["pergunta"]["questions"], _decisions(state))
        return {"respostas_produto": [a.to_dict() for a in answers]}

    def humano_pergunta(state, config=None):
        questions = state["pergunta"]["questions"]
        prod = state.get("respostas_produto") or []
        escalated = [i for i, a in enumerate(prod) if a["action"] != "responder"]
        view = []
        for i, (q, a) in enumerate(zip(questions, prod), start=1):
            entry = {"numero": i, "pergunta": q.get("question", ""), "opcoes": [o.get("label") for o in q.get("options") or []],
                     "aceita_texto_livre": q.get("custom", True) is not False}
            if a["action"] == "responder":
                entry.update(situacao="respondida pelo Agente de Produto", resposta=a["answer"],
                             fonte=a["source"], citacao=a["citation"])
            else:
                entry.update(situacao="aguardando você", motivo_escalada=a["reason"])
            view.append(entry)
        payload = {
            "tipo": "pergunta",
            "contexto": {"etapa": state.get("etapa"), "change": state.get("change"), "perguntas": view},
            "respostas_aceitas": ("{\"respostas\": [[...], ...]}: uma lista por pergunta 'aguardando você', na ordem "
                                  "(números " + ", ".join(str(i + 1) for i in escalated) + "); cada lista tem os rótulos "
                                  "das opções escolhidas ou um texto livre, quando a pergunta aceita."),
            "exemplo": {"respostas": [[(questions[i].get("options") or [{"label": "sua resposta"}])[0].get("label")] for i in escalated]},
            "acoes": [action("responder", "Responder", [question_field(i + 1, questions[i]) for i in escalated],
                             fields_in="respostas")],
        }

        def validate(resp):
            raw = resp.get("respostas") if isinstance(resp, dict) else None
            if not isinstance(raw, list) or len(raw) != len(escalated):
                return False, f"envie {{\"respostas\": [...]}} com exatamente {len(escalated)} resposta(s)"
            out = []
            for i, r in zip(escalated, raw):
                r = [r] if isinstance(r, str) else r
                if not isinstance(r, list) or not r or not all(isinstance(x, str) and x.strip() for x in r):
                    return False, f"a resposta da pergunta {i + 1} precisa ser uma lista de textos não vazios"
                q = questions[i]
                labels = [o.get("label") for o in q.get("options") or []]
                if q.get("custom", True) is False and not all(x in labels for x in r):
                    return False, f"a pergunta {i + 1} só aceita as opções: {', '.join(labels)}"
                out.append([x.strip() for x in r])
            return True, out

        answers = ask(payload, validate)
        return {"respostas_humanas": answers,
                "historico": [_decision_entry("pergunta", answers, config)]}

    @guarded(etapa_of)
    def dev_responder(state):
        q = state["pergunta"]
        prod = state.get("respostas_produto") or []
        human = list(state.get("respostas_humanas") or [])
        final, record = [], []
        for question, a in zip(q["questions"], prod):
            if a["action"] == "responder":
                answer, origin = a["answer"], "Agente de Produto"
            else:
                answer, origin = human.pop(0), "humano"
            final.append(answer)
            record.append({"pergunta": question.get("question", ""), "resposta": answer, "origem": origin,
                           "fonte": a.get("source", ""), "citacao": a.get("citation", ""),
                           "motivo_escalada": a.get("reason", "") if origin == "humano" else ""})
        with deps.open(state["run_id"]) as (_, drv):
            delivered = drv.answer(state["sessao_dev"], q["request_id"], final)
        return {"pergunta": None, "respostas_produto": [], "respostas_humanas": [],
                "perguntas_registro": [{"etapa": state.get("etapa"), "request_id": q["request_id"],
                                        "entregue": delivered, "perguntas": record}]}

    def _artifacts(state) -> dict[str, str]:
        change_dir = Path(state["workspace"]) / "openspec" / "changes" / (state.get("change") or "")
        files = [change_dir / n for n in ("proposal.md", "design.md", "tasks.md")] + sorted(change_dir.glob("specs/**/*.md"))
        return {str(p.relative_to(change_dir)): p.read_text(encoding="utf-8") for p in files if p.is_file()}

    def produto_prerevisao(state):
        pre = deps.product(state["run_id"]).prereview(_item(state), state.get("resumo_decisoes") or "", _artifacts(state),
                                                      _decisions(state))
        return {"prerevisao": pre.to_dict()}

    def humano_specs(state, config=None):
        arts = _artifacts(state)
        payload = {
            "tipo": "aprovacao_specs",
            "contexto": {
                "change": state.get("change"),
                "pasta": str(Path(state["workspace"]) / "openspec" / "changes" / (state.get("change") or "")),
                "artefatos": sorted(arts),
                "proposal": arts.get("proposal.md", ""),
                "specs": {k: v for k, v in arts.items() if k.startswith("specs/")},
                "prerevisao": state.get("prerevisao") or {},
            },
            "respostas_aceitas": ['{"decisao": "aprovar"}', '{"decisao": "ajustar", "orientacao": "o que mudar"}',
                                  '{"decisao": "rejeitar"}'],
            "exemplo": {"decisao": "aprovar"},
            "acoes": decision_actions([("aprovar", "Aprovar", None, ""),
                                       ("ajustar", "Ajustar", True, "O que mudar nas specs"),
                                       ("rejeitar", "Rejeitar", None, "")]),
        }
        d = ask(payload, lambda r: _decision(r, {"aprovar": False, "ajustar": True, "rejeitar": False}))
        hist = [_decision_entry("aprovacao_specs", d, config)]
        if d["decisao"] == "aprovar":
            return {"etapa": "apply", "proximo": "dev_preparar", "historico": hist}
        if d["decisao"] == "ajustar":
            return {"etapa": "ajuste", "orientacao": d["orientacao"], "proximo": "dev_preparar", "historico": hist}
        return {"estado_final": FINAL_ABANDONED, "causa": "specs rejeitadas na aprovação", "proximo": "encerrar", "historico": hist}

    @guarded(lambda s: "revisao")
    def trivial(state):
        with deps.open(state["run_id"]) as (sb, _):
            try:
                commands = load_repo_config(sb.workspace).trivial_fixes
            except RepoConfigError as exc:
                return {"historico": [{"tipo": "trivial", "status": "pulada", "detail": str(exc)}]}
            check, _ = _check_for("apply", sb, state)
            result = run_trivial_fixes(commands, sb.exec, sb.workspace, check, state.get("change"))
        return {"historico": [{"tipo": "trivial", **result.to_dict()}]}

    @guarded(lambda s: "revisao")
    def revisor_preparar(state):
        volta = int(state.get("volta_revisao") or 0) + 1
        with deps.open(state["run_id"]) as (_, drv):
            session = drv.create_session(f"frente {state['run_id']}: Revisor, volta {volta}")
        return {"volta_revisao": volta, "sessao_revisor": session, "veredito": None, "falha": None,
                "sessoes_revisor": [{"volta": volta, "sessao": session}],
                "envio_revisor": {"chave": f"{state['run_id']}:revisao:{volta}", "texto": review_prompt(state["change"], volta)}}

    @guarded(lambda s: "revisao")
    def revisor_enviar(state):
        with deps.open(state["run_id"]) as (_, drv):
            drv.send(state["sessao_revisor"], state["envio_revisor"]["chave"], state["envio_revisor"]["texto"],
                     model=deps.review_model(), tools=TOOLS_OFF)
        return {}

    @guarded(lambda s: "revisao")
    def revisor_acompanhar(state, config=None):
        run_id, volta = state["run_id"], int(state["volta_revisao"])
        session, key = state["sessao_revisor"], state["envio_revisor"]["chave"]
        counters = StepCounters()
        retried = False
        should_stop = should_stop_for(config)
        with deps.open(run_id, progress=_writer()) as (sb, drv):
            while True:
                result = drv.follow("revisao", session, check=lambda: CheckResult(True, "revisão terminada"),
                                    timeout_active_s=settings().review_timeout_s, counters=counters, expect_send_key=key,
                                    should_stop=should_stop)
                if result.outcome is Outcome.QUESTION:
                    drv.answer(session, result.question.request_id,
                               [[REVIEW_AUTO_ANSWER] for _ in result.question.questions])
                    continue
                if result.outcome is not Outcome.COMPLETED:
                    return {"falha": _failure("revisao", result.outcome.value, result.detail),
                            "historico": [_step_entry("revisao", result.outcome.value, result.detail, counters)]}
                discarded = guard_reviewer_edits(sb.workspace)
                try:
                    verdict = parse_verdict(result.counters.last_message)
                    break
                except VerdictError as exc:
                    if retried:
                        detail = f"o Revisor não produziu um veredito válido depois de uma nova tentativa: {exc}"
                        return {"falha": _failure("revisao", "veredito_invalido", detail),
                                "historico": [_step_entry("revisao", "veredito_invalido", detail, counters)]}
                    retried = True
                    key = f"{key}:veredito"
                    drv.send(session, key, REVIEW_RETRY_TEXT.format(error=exc), model=deps.review_model(), tools=TOOLS_OFF)
        entry = {"tipo": "revisao", "volta": volta, "resultado": verdict.result,
                 "achados": [f.to_dict() for f in verdict.findings], "nova_tentativa_veredito": retried,
                 "aviso": f"alterações deixadas pelo Revisor foram descartadas: {', '.join(discarded)}" if discarded else ""}
        update: dict[str, Any] = {"veredito": verdict.to_dict(), "gasto": deps.spend(run_id),
                                  "historico": [_step_entry("revisao", "concluida", verdict.result, counters), entry]}
        if verdict.result == "devolvida":
            update["achados"] = {"veredito": verdict.to_dict(), "volta": volta}
            if volta < MAX_ROUNDS:
                update["etapa"] = "correcao"
        return update

    def humano_revisao(state, config=None):
        verdict = state.get("veredito") or {}
        payload = {
            "tipo": "revisao_esgotada",
            "contexto": {"voltas": state.get("volta_revisao"), "achados": verdict.get("findings", []), "change": state.get("change")},
            "respostas_aceitas": ['{"decisao": "aceitar"}', '{"decisao": "mais_uma_volta", "orientacao": "o que priorizar"}',
                                  '{"decisao": "abandonar"}'],
            "exemplo": {"decisao": "mais_uma_volta", "orientacao": "corrija só o bloqueante do comando done"},
            "acoes": decision_actions([("aceitar", "Aceitar como está", None, ""),
                                       ("mais_uma_volta", "Mais uma volta", True, "O que priorizar na correção"),
                                       ("abandonar", "Abandonar", None, "")]),
        }
        d = ask(payload, lambda r: _decision(r, {"aceitar": False, "mais_uma_volta": True, "abandonar": False}))
        hist = [_decision_entry("revisao_esgotada", d, config)]
        if d["decisao"] == "aceitar":
            return {"proximo": "entregar", "historico": hist}
        if d["decisao"] == "mais_uma_volta":
            return {"etapa": "correcao", "orientacao": d["orientacao"], "proximo": "dev_preparar", "historico": hist}
        return {"estado_final": FINAL_ABANDONED, "causa": f"revisão esgotada depois de {state.get('volta_revisao')} voltas",
                "proximo": "encerrar", "historico": hist}

    def humano_falha(state, config=None):
        f = state["falha"]
        payload = {
            "tipo": "falha_etapa",
            "contexto": {"etapa": f["etapa"], "resultado": f["resultado"], "causa": f["detalhe"],
                         "orcamento_esgotado": f.get("orcamento_esgotado", False), "workspace": state.get("workspace")},
            "respostas_aceitas": ['{"decisao": "tentar_de_novo", "orientacao": "(opcional)"}', '{"decisao": "abandonar"}'],
            "exemplo": {"decisao": "tentar_de_novo", "orientacao": ""},
            "acoes": decision_actions([("tentar_de_novo", "Tentar de novo", False, "Orientação para o agente (opcional)"),
                                       ("abandonar", "Abandonar", None, "")]),
        }
        d = ask(payload, lambda r: _decision(r, {"tentar_de_novo": False, "abandonar": False}))
        hist = [_decision_entry("falha_etapa", d, config)]
        if d["decisao"] == "abandonar":
            return {"estado_final": FINAL_FAILED, "causa": f"etapa {f['etapa']}: {f['resultado']}: {f['detalhe'][:300]}",
                    "proximo": "encerrar", "historico": hist}
        if f["etapa"] == "revisao":
            # Refaz a mesma volta de revisão, numa sessão nova.
            return {"volta_revisao": max(0, int(state.get("volta_revisao") or 1) - 1), "falha": None,
                    "proximo": "revisor_preparar", "historico": hist}
        return {"orientacao": d["orientacao"], "proximo": "dev_preparar", "historico": hist}

    def entregar(state):
        ok, detail = gitops.deliver(Path(state["repo"]), Path(state["workspace"]), state["branch"])
        return {"entrega": {"ok": ok, "detalhe": detail}, "estado_final": FINAL_READY}

    def save_transcripts(state) -> dict[str, Any]:
        """Grava o histórico de cada sessão de agente em runs/<id>/sessoes/, antes de remover o sandbox."""
        sessions = {}
        if state.get("sessao_dev"):
            sessions["dev"] = state["sessao_dev"]
        for s in state.get("sessoes_revisor") or []:
            sessions[f"revisor-{s['volta']}"] = s["sessao"]  # volta refeita: fica a última sessão
        if not sessions:
            return {"gravadas": [], "falhas": {}}
        try:
            ok, errors = deps.transcripts(state["run_id"], sessions)
        except Exception as exc:
            ok, errors = {}, {name: f"{type(exc).__name__}: {exc}"[:300] for name in sessions}
        out_dir = Path(state["run_dir"]) / "sessoes"
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, messages in ok.items():
            (out_dir / f"{name}.json").write_text(json.dumps({"sessao": sessions[name], "mensagens": messages},
                                                             ensure_ascii=False))
        return {"gravadas": sorted(ok), "falhas": errors}

    def encerrar(state):
        run_id, run_dir = state["run_id"], Path(state["run_dir"])
        if sbx.is_final(run_dir):
            return {}
        spend: dict[str, float] = {}
        notes = []
        transcricoes: dict[str, Any] = {}
        if state.get("provisionado"):
            transcricoes = save_transcripts(state)
            try:
                spend = deps.spend(run_id, settled=True)
            except Exception as exc:
                notes.append(f"gasto não lido: {exc}")
            try:
                deps.teardown(run_id)
            except Exception as exc:
                notes.append(f"remoção do sandbox falhou: {exc} (rode `factory cleanup`)")
        final_state = dict(state)
        final_state["transcricoes"] = transcricoes
        if notes:
            final_state["causa"] = "; ".join([state.get("causa") or "", *notes]).strip("; ")
        path = write_report(run_dir, final_state, spend)
        sbx.mark_final(run_dir, {"run_id": run_id, "estado_final": state.get("estado_final"), "causa": final_state.get("causa", "")})
        return {"relatorio": str(path), "gasto": spend, "transcricoes": transcricoes,
                **({"causa": final_state["causa"]} if notes else {})}

    return {
        "validar_entrada": validar_entrada, "provisionar": provisionar,
        "dev_preparar": dev_preparar, "dev_enviar": dev_enviar, "dev_acompanhar": dev_acompanhar, "commit": commit,
        "produto_responder": produto_responder, "humano_pergunta": humano_pergunta, "dev_responder": dev_responder,
        "produto_prerevisao": produto_prerevisao, "humano_specs": humano_specs,
        "trivial": trivial, "revisor_preparar": revisor_preparar, "revisor_enviar": revisor_enviar,
        "revisor_acompanhar": revisor_acompanhar, "humano_revisao": humano_revisao,
        "humano_falha": humano_falha, "entregar": entregar, "encerrar": encerrar,
    }
