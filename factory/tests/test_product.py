"""Agente de Produto com respostas de modelo gravadas (spec product-agent)."""

import json

import pytest

from factory.item import RoadmapItem
from factory.product import UNAVAILABLE, LLMError, ProductAgent, find_source, normalize

ITEM = RoadmapItem(id="item-q3", title="Prioridade nas tarefas",
                   description="As tarefas precisam ter prioridade, e a lista deve mostrar isso de algum jeito.")
SUMMARY = """# Resumo de decisões

- A prioridade tem três níveis: `alta`, `media` e `baixa`.
- Uma tarefa criada sem prioridade fica com prioridade `media`.
"""

Q_LEVELS = {"question": "Quantos níveis de prioridade?", "custom": True,
            "options": [{"label": "Três (alta/media/baixa)"}, {"label": "Numérico 1-5"}]}
Q_DEFAULT = {"question": "Qual a prioridade padrão?", "custom": True, "options": []}
Q_EDIT = {"question": "Dá para mudar a prioridade de uma tarefa existente?", "custom": True,
          "options": [{"label": "Sim"}, {"label": "Não"}]}


class Recorded:
    """LLM falso: devolve as respostas gravadas em ordem e guarda as mensagens recebidas."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def complete(self, messages):
        self.calls.append(messages)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)


# --- respostas (7.1) ------------------------------------------------------------------------------

def test_valid_answers_with_sources():
    llm = Recorded({"respostas": [
        {"acao": "responder", "resposta": ["Três (alta/media/baixa)"], "citacao": "A prioridade tem três níveis: alta, media e baixa."},
        {"acao": "responder", "resposta": "media", "citacao": "Uma tarefa criada sem prioridade fica com prioridade media"},
        {"acao": "escalar", "motivo": "o resumo não fala de editar prioridade"},
    ]})
    answers = ProductAgent(llm).answer_questions(ITEM, SUMMARY, [Q_LEVELS, Q_DEFAULT, Q_EDIT])
    assert [a.action for a in answers] == ["responder", "responder", "escalar"]
    assert answers[0].source == "resumo" and answers[1].answer == ["media"]
    assert "editar" in answers[2].reason
    prompt = llm.calls[0][1]["content"]
    assert "RESUMO DE DECISÕES" in prompt and "Dá para mudar" in prompt


def test_invalid_format_twice_escalates_all():
    llm = Recorded("isto não é json", {"respostas": []})
    answers = ProductAgent(llm).answer_questions(ITEM, SUMMARY, [Q_LEVELS, Q_DEFAULT])
    assert all(a.action == "escalar" and a.reason.startswith(UNAVAILABLE) for a in answers)
    assert len(llm.calls) == 2


def test_invalid_then_valid_uses_second_attempt():
    llm = Recorded("```json\n{\"respostas\": 3}\n```",
                   {"respostas": [{"acao": "escalar", "motivo": "x"}]})
    answers = ProductAgent(llm).answer_questions(ITEM, SUMMARY, [Q_EDIT])
    assert answers[0].action == "escalar" and answers[0].reason == "x"


def test_budget_exhausted_escalates_without_retry():
    llm = Recorded(LLMError("orçamento da chave do Produto esgotado"))
    answers = ProductAgent(llm).answer_questions(ITEM, SUMMARY, [Q_LEVELS])
    assert answers[0].action == "escalar" and "orçamento" in answers[0].reason
    assert len(llm.calls) == 1


# --- citação (7.2) ------------------------------------------------------------------------------

def test_existing_citation_is_accepted_and_normalized():
    assert normalize("  A  `Prioridade`\n tem ") == "a prioridade tem"
    sources = {"item": "Prioridade nas tarefas", "resumo": SUMMARY}
    assert find_source("a prioridade tem TRÊS níveis: alta, media e baixa", sources) == "resumo"
    assert find_source("Prioridade nas tarefas", sources) == "item"


def test_invented_citation_becomes_escalation():
    llm = Recorded({"respostas": [
        {"acao": "responder", "resposta": ["Sim"], "citacao": "A prioridade pode ser editada pelo comando edit."},
    ]})
    answer = ProductAgent(llm).answer_questions(ITEM, SUMMARY, [Q_EDIT])[0]
    assert answer.action == "escalar"
    assert "citação não encontrada" in answer.reason
    assert answer.citation.startswith("A prioridade pode ser editada")


def test_empty_summary_uses_only_item():
    llm = Recorded({"respostas": [
        {"acao": "responder", "resposta": ["Três (alta/media/baixa)"], "citacao": "A prioridade tem três níveis"},
    ]})
    answer = ProductAgent(llm).answer_questions(ITEM, "", [Q_LEVELS])[0]
    assert answer.action == "escalar"  # a citação só existiria no resumo, que está vazio
    assert "(vazio)" in llm.calls[0][1]["content"]


def test_too_short_citation_is_rejected():
    assert find_source("a", {"item": "a prioridade"}) is None


def test_answer_outside_closed_options_escalates():
    q = {"question": "Qual nível?", "custom": False, "options": [{"label": "alta"}, {"label": "baixa"}]}
    llm = Recorded({"respostas": [{"acao": "responder", "resposta": ["media"],
                                   "citacao": "Uma tarefa criada sem prioridade fica com prioridade media"}]})
    assert ProductAgent(llm).answer_questions(ITEM, SUMMARY, [q])[0].action == "escalar"


# --- pré-revisão (7.3) ----------------------------------------------------------------------------

ARTIFACTS = {"proposal.md": "# Proposal\n\nAdicionar prioridade.", "specs/todo-cli/spec.md": "### Requirement: Prioridade"}


def test_prereview_aligned():
    pr = ProductAgent(Recorded({"veredito": "alinhada", "divergencias": []})).prereview(ITEM, SUMMARY, ARTIFACTS)
    assert pr.verdict == "alinhada" and pr.divergences == []


def test_prereview_out_of_scope():
    llm = Recorded({"veredito": "divergente", "divergencias": [
        {"tipo": "fora_do_escopo", "trecho": "ordenar a lista por prioridade", "referencia": "nenhuma fonte"}]})
    pr = ProductAgent(llm).prereview(ITEM, SUMMARY, ARTIFACTS)
    assert pr.verdict == "divergente"
    assert pr.divergences[0]["tipo"] == "fora_do_escopo"
    assert "proposal.md" in llm.calls[0][1]["content"]


def test_prereview_verdict_follows_divergences():
    llm = Recorded({"veredito": "alinhada", "divergencias": [
        {"tipo": "decisao_sem_fonte", "trecho": "edição via `edit`", "referencia": "nenhuma fonte"}]})
    assert ProductAgent(llm).prereview(ITEM, SUMMARY, ARTIFACTS).verdict == "divergente"


def test_prereview_model_failure_is_unavailable():
    llm = Recorded({"veredito": "talvez"}, {"divergencias": [{"tipo": "outro"}]})
    pr = ProductAgent(llm).prereview(ITEM, SUMMARY, ARTIFACTS)
    assert pr.verdict == "indisponivel" and pr.cause.startswith(UNAVAILABLE)


# --- custo limitado por chamada (teto de tokens, raciocínio, nova tentativa) ---------------------

import httpx  # noqa: E402

from factory.product import GatewayLLM, RetryableLLMError  # noqa: E402


def gateway_llm(responses, **kw):
    """GatewayLLM com transporte falso; `responses` é uma lista de httpx.Response ou exceções, em ordem."""
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    return GatewayLLM("http://gw", "sk-p", "factory-product", transport=httpx.MockTransport(handler), **kw), seen


def completion(content, finish="stop"):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}]})


def test_request_has_token_cap_and_reasoning_control():
    llm, seen = gateway_llm([completion("{}")], max_tokens=4000, reasoning="low")
    llm.complete([{"role": "user", "content": "x"}])
    assert seen[0]["max_tokens"] == 4000
    assert seen[0]["reasoning"] == {"effort": "low"}
    assert seen[0]["response_format"] == {"type": "json_object"}
    llm_off, seen_off = gateway_llm([completion("{}")], reasoning="off")
    llm_off.complete([])
    assert seen_off[0]["reasoning"] == {"enabled": False}
    llm_none, seen_none = gateway_llm([completion("{}")], reasoning="")
    llm_none.complete([])
    assert "reasoning" not in seen_none[0]
    with pytest.raises(ValueError):
        GatewayLLM("http://gw", "k", "m", reasoning="max")


def test_truncated_response_is_retryable():
    llm, _ = gateway_llm([completion("", finish="length")], max_tokens=10)
    with pytest.raises(RetryableLLMError, match="cortada no limite de 10"):
        llm.complete([])


def test_timeout_then_valid_prereview_uses_second_attempt():
    ok = json.dumps({"veredito": "alinhada", "divergencias": []})
    llm, seen = gateway_llm([httpx.ReadTimeout("lento"), completion(ok)], timeout=5)
    pr = ProductAgent(llm).prereview(ITEM, SUMMARY, ARTIFACTS)
    assert pr.verdict == "alinhada" and len(seen) == 2


def test_truncated_twice_is_unavailable_with_cause():
    llm, seen = gateway_llm([completion("", "length"), completion("", "length")], max_tokens=10)
    pr = ProductAgent(llm).prereview(ITEM, SUMMARY, ARTIFACTS)
    assert pr.verdict == "indisponivel" and "cortada" in pr.cause and len(seen) == 2


def test_budget_error_from_gateway_is_not_retried():
    llm, seen = gateway_llm([httpx.Response(400, text='{"error": "Budget has been exceeded"}')])
    answers = ProductAgent(llm).answer_questions(ITEM, SUMMARY, [Q_LEVELS])
    assert answers[0].action == "escalar" and "orçamento" in answers[0].reason and len(seen) == 1


# --- decisões humanas da frente como fonte ------------------------------------------------------

from factory.product import format_decisions  # noqa: E402

RECORDS = [{"perguntas": [
    {"pergunta": "Quantos níveis?", "resposta": ["Três"], "origem": "Agente de Produto"},
    {"pergunta": "Dá para mudar a prioridade de uma tarefa existente?", "resposta": ["Não, só na criação"], "origem": "humano"},
]}]


def test_format_decisions_keeps_only_human_answers_and_guidance():
    text = format_decisions(RECORDS, ["fixe o rótulo como [alta]", ""])
    assert "Dá para mudar a prioridade" in text and "Não, só na criação" in text
    assert "Quantos níveis" not in text  # resposta do próprio Produto não vira fonte
    assert "fixe o rótulo como [alta]" in text
    assert format_decisions([]) == ""


def test_repeated_question_answered_from_human_decision():
    decisions = format_decisions(RECORDS)
    llm = Recorded({"respostas": [{"acao": "responder", "resposta": ["Não"],
                                   "citacao": "Resposta da pessoa responsável: Não, só na criação"}]})
    a = ProductAgent(llm).answer_questions(ITEM, SUMMARY, [Q_EDIT], decisions)[0]
    assert a.action == "responder" and a.source == "decisoes"
    assert "DECISÕES HUMANAS DESTA FRENTE" in llm.calls[0][1]["content"] and "Não, só na criação" in llm.calls[0][1]["content"]


def test_prereview_prompt_includes_human_decisions():
    llm = Recorded({"veredito": "alinhada", "divergencias": []})
    ProductAgent(llm).prereview(ITEM, SUMMARY, ARTIFACTS, format_decisions(RECORDS))
    prompt = llm.calls[0][1]["content"]
    assert "DECISÕES HUMANAS DESTA FRENTE" in prompt and "Não, só na criação" in prompt
    assert "três fontes" in llm.calls[0][0]["content"]
