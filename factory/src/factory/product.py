"""Agente de Produto: responde às perguntas do Dev e faz a pré-revisão da change, com base em fontes.

Fontes: só o item de roadmap e o resumo de decisões do explore. Uma resposta precisa citar um trecho
literal de uma delas; o host confere a citação (normalizando espaços, caixa e marcação) e, se ela não
for encontrada, a pergunta é escalada para o humano. A pré-revisão só informa: nunca aprova nem rejeita.

Roda no host, numa chamada direta ao gateway (alias `factory-product`, chave virtual do papel Produto),
sem OpenCode e sem ferramentas, com teto de tokens de saída e raciocínio controlado (custo limitado por
chamada). Resposta fora do formato, tempo esgotado ou resposta cortada no teto: uma nova tentativa; falhou
de novo, o comportamento é conservador (escala as perguntas; pré-revisão "indisponível").
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

import httpx

from factory.item import RoadmapItem, item_text

DIVERGENCE_TYPES = {
    "fora_do_escopo": "fora do escopo",
    "item_nao_coberto": "item não coberto",
    "decisao_sem_fonte": "decisão sem fonte",
    "contradicao_com_resumo": "contradição com o resumo",
}
UNAVAILABLE = "Agente de Produto indisponível"


class LLMError(RuntimeError):
    """Erro do modelo que uma nova tentativa não resolve (ex.: orçamento esgotado)."""


class RetryableLLMError(LLMError):
    """Erro passageiro: tempo esgotado ou resposta cortada no limite de tokens. Vale uma nova tentativa."""


class LLM(Protocol):
    def complete(self, messages: list[dict[str, str]]) -> str: ...


# Controle do raciocínio do modelo, no formato do OpenRouter (verificado em NOTES.md, "Custo da
# pré-revisão"): sem ele, a pré-revisão chegou a gerar 131 mil tokens de raciocínio numa chamada.
REASONING = {"low": {"effort": "low"}, "off": {"enabled": False}}


class GatewayLLM:
    """Chamada ao gateway com a chave do Produto, pedindo JSON, com teto de tokens de saída."""

    def __init__(self, base_url: str, key: str, model: str, *, timeout: float = 180, max_tokens: int = 8000,
                 reasoning: str = "low", transport: httpx.BaseTransport | None = None) -> None:
        if reasoning and reasoning not in REASONING:
            raise ValueError(f"reasoning inválido: {reasoning!r} (use low, off ou vazio)")
        self.base_url, self.key, self.model = base_url, key, model
        self.timeout, self.max_tokens, self.reasoning = timeout, max_tokens, reasoning
        self._transport = transport

    def body(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        body: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0,
                                "response_format": {"type": "json_object"}, "max_tokens": self.max_tokens}
        if self.reasoning:
            body["reasoning"] = REASONING[self.reasoning]
        return body

    def complete(self, messages: list[dict[str, str]]) -> str:
        try:
            with httpx.Client(base_url=self.base_url, timeout=self.timeout, transport=self._transport) as c:
                resp = c.post("/v1/chat/completions", headers={"Authorization": f"Bearer {self.key}"},
                              json=self.body(messages))
        except httpx.TimeoutException as exc:
            raise RetryableLLMError(f"tempo esgotado ({self.timeout:.0f}s) na chamada ao modelo") from exc
        except httpx.HTTPError as exc:
            raise RetryableLLMError(f"{type(exc).__name__}: {exc}") from exc
        if resp.status_code >= 400:
            body = resp.text[:300]
            if "budget" in body.lower():
                raise LLMError(f"orçamento da chave do Produto esgotado ({body})")
            raise LLMError(f"HTTP {resp.status_code}: {body}")
        try:
            choice = resp.json()["choices"][0]
            content = choice["message"].get("content") or ""
        except (KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"resposta inesperada do gateway: {resp.text[:300]}") from exc
        if choice.get("finish_reason") == "length":
            raise RetryableLLMError(f"resposta cortada no limite de {self.max_tokens} tokens de saída")
        return content


# --- normalização e citação ---------------------------------------------------------------------
def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[`*_]", "", text)
    text = text.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", text).strip()


def find_source(citation: str, sources: dict[str, str]) -> str | None:
    """Nome da fonte que contém a citação (normalizada), ou None."""
    cit = normalize(citation).strip(" .;:,-\"'")
    if len(cit) < 8:
        return None
    for name, text in sources.items():
        if text and cit in normalize(text):
            return name
    return None


def _sources(item: RoadmapItem, summary: str, decisions: str = "") -> dict[str, str]:
    return {"item": item_text(item), "resumo": summary or "", "decisoes": decisions or ""}


def _sources_block(item: RoadmapItem, summary: str, decisions: str) -> str:
    return (
        f"ITEM:\n{item_text(item)}\n\nRESUMO DE DECISÕES:\n{summary.strip() or '(vazio)'}\n\n"
        f"DECISÕES HUMANAS DESTA FRENTE:\n{decisions.strip() or '(nenhuma ainda)'}\n\n"
    )


def _parse_json(text: str) -> Any:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    return json.loads(text)


# --- respostas às perguntas ---------------------------------------------------------------------
@dataclass
class Answer:
    """Decisão do Agente de Produto sobre uma pergunta do Dev."""

    question: str
    action: str  # "responder" | "escalar"
    answer: list[str] = field(default_factory=list)
    citation: str = ""
    source: str = ""  # "item" | "resumo"
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


ANSWER_SYSTEM = """Você é o Agente de Produto de uma fábrica de software. Um agente desenvolvedor fez perguntas sobre
os requisitos de um item do roadmap. Responda SOMENTE com base em três fontes: o ITEM, o RESUMO DE DECISÕES e as
DECISÕES HUMANAS DESTA FRENTE (respostas que a pessoa responsável já deu e orientações dela).

Para cada pergunta, na mesma ordem, escolha uma ação:
- "responder": só quando uma das fontes responde à pergunta. Copie em "citacao" um trecho LITERAL (palavra por
  palavra) da fonte que sustenta a resposta. Em "resposta", dê a resposta: se a pergunta tem opções, use os
  rótulos exatos das opções; senão, uma frase curta.
- "escalar": quando as fontes não respondem, respondem só em parte ou você precisaria supor algo. Explique em
  "motivo" o que falta. Na dúvida, escale: uma pessoa vai responder.

Responda só com JSON neste formato:
{"respostas": [{"acao": "responder", "resposta": ["..."], "citacao": "..."}, {"acao": "escalar", "motivo": "..."}]}"""


def _questions_prompt(item: RoadmapItem, summary: str, questions: list[dict[str, Any]], decisions: str = "") -> str:
    qs = []
    for i, q in enumerate(questions, start=1):
        opts = "; ".join(f"{o.get('label')}: {o.get('description', '')}" for o in q.get("options") or [])
        qs.append(f"{i}. {q.get('question', '')}" + (f"\n   opções: {opts}" if opts else "")
                  + ("" if q.get("custom", True) is not False else "\n   (só aceita uma das opções)"))
    return _sources_block(item, summary, decisions) + "PERGUNTAS DO DESENVOLVEDOR:\n" + "\n".join(qs)


def _validate_answers(data: Any, questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = data.get("respostas") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) != len(questions):
        raise ValueError("lista 'respostas' ausente ou com tamanho diferente do número de perguntas")
    for r in items:
        if not isinstance(r, dict) or r.get("acao") not in ("responder", "escalar"):
            raise ValueError("cada resposta precisa de 'acao' igual a 'responder' ou 'escalar'")
        if r["acao"] == "responder":
            resp = r.get("resposta")
            if isinstance(resp, str):
                r["resposta"] = [resp]
            if not r.get("resposta") or not all(isinstance(x, str) and x.strip() for x in r["resposta"]):
                raise ValueError("'responder' sem 'resposta'")
            if not isinstance(r.get("citacao"), str):
                raise ValueError("'responder' sem 'citacao'")
    return items


def format_decisions(records: list[dict[str, Any]], guidance: list[str] | None = None) -> str:
    """Texto das decisões humanas da frente, usado como fonte pelo Produto.

    `records`: o registro de perguntas da frente; entram só as respostas de origem "humano" (as do próprio
    Produto não viram fonte). `guidance`: orientações humanas de ajuste das specs.
    """
    lines = []
    for rec in records:
        for q in rec.get("perguntas", []):
            if q.get("origem") == "humano":
                lines.append(f"Pergunta: {q.get('pergunta', '')}\nResposta da pessoa responsável: {'; '.join(q.get('resposta') or [])}")
    for g in guidance or []:
        if g.strip():
            lines.append(f"Orientação da pessoa responsável para ajustar as specs: {g.strip()}")
    return "\n\n".join(lines)


class ProductAgent:
    def __init__(self, llm: LLM, *, attempts: int = 2) -> None:
        self.llm = llm
        self.attempts = attempts

    def _ask(self, system: str, user: str, validate) -> tuple[Any, str]:
        """Chama o modelo até `attempts` vezes. Devolve (dado validado, "") ou (None, causa)."""
        cause = ""
        for _ in range(self.attempts):
            try:
                raw = self.llm.complete([{"role": "system", "content": system}, {"role": "user", "content": user}])
            except RetryableLLMError as exc:
                cause = str(exc)  # tempo esgotado ou resposta cortada: vale a próxima tentativa
                continue
            except LLMError as exc:
                return None, str(exc)  # erro do gateway (ex.: orçamento): tentar de novo não ajuda
            try:
                return validate(_parse_json(raw)), ""
            except (ValueError, json.JSONDecodeError) as exc:
                cause = f"resposta fora do formato: {exc}"
        return None, cause

    def answer_questions(self, item: RoadmapItem, summary: str, questions: list[dict[str, Any]],
                         decisions: str = "") -> list[Answer]:
        """`decisions`: decisões humanas já tomadas na frente, em texto (ver `format_decisions`)."""
        data, cause = self._ask(ANSWER_SYSTEM, _questions_prompt(item, summary, questions, decisions),
                                lambda d: _validate_answers(d, questions))
        if data is None:
            return [Answer(q.get("question", ""), "escalar", reason=f"{UNAVAILABLE}: {cause}") for q in questions]
        sources = _sources(item, summary, decisions)
        out: list[Answer] = []
        for q, r in zip(questions, data):
            text = q.get("question", "")
            if r["acao"] == "escalar":
                out.append(Answer(text, "escalar", reason=str(r.get("motivo") or "sem motivo informado")))
                continue
            source = find_source(r["citacao"], sources)
            if source is None:
                out.append(Answer(text, "escalar", citation=r["citacao"],
                                  reason="citação não encontrada no item, no resumo nem nas decisões da frente"))
                continue
            labels = [o.get("label") for o in q.get("options") or []]
            if q.get("custom", True) is False and not all(a in labels for a in r["resposta"]):
                out.append(Answer(text, "escalar", reason="a resposta não é uma das opções aceitas pela pergunta"))
                continue
            out.append(Answer(text, "responder", answer=list(r["resposta"]), citation=r["citacao"], source=source))
        return out

    # --- pré-revisão ----------------------------------------------------------------------------
    def prereview(self, item: RoadmapItem, summary: str, artifacts: dict[str, str], decisions: str = "") -> "PreReview":
        data, cause = self._ask(PREREVIEW_SYSTEM, _prereview_prompt(item, summary, artifacts, decisions), _validate_prereview)
        if data is None:
            return PreReview("indisponivel", [], cause=f"{UNAVAILABLE}: {cause}")
        return data


@dataclass
class PreReview:
    verdict: str  # "alinhada" | "divergente" | "indisponivel"
    divergences: list[dict[str, str]]
    cause: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


PREREVIEW_SYSTEM = f"""Você é o Agente de Produto de uma fábrica de software. Um agente desenvolvedor propôs uma change
(proposal, specs, design e tasks) para um item do roadmap. Compare a change com as três fontes de verdade: o ITEM,
o RESUMO DE DECISÕES e as DECISÕES HUMANAS DESTA FRENTE (respostas e orientações que a pessoa responsável já deu).
Um comportamento sustentado por qualquer uma das três tem fonte. Não confie em seções de "suposições" da change:
leia os requisitos e o design de fato.

Liste cada divergência com um destes tipos:
- "fora_do_escopo": a change pede ou faz algo que nenhuma das fontes pede;
- "item_nao_coberto": algo pedido pelo item ou decidido no resumo ou nas decisões humanas não aparece na change;
- "decisao_sem_fonte": a change decide um comportamento sobre o qual as fontes não dizem nada;
- "contradicao_com_resumo": a change contradiz o resumo de decisões ou uma decisão humana da frente.

Para cada divergência: "trecho" (texto copiado da change) e "referencia" (trecho da fonte, ou "nenhuma fonte").
Veredito: "alinhada" se não houver divergências; senão "divergente". Você só informa; quem decide é uma pessoa.

Responda só com JSON: {{"veredito": "alinhada|divergente", "divergencias": [{{"tipo": "...", "trecho": "...", "referencia": "..."}}]}}"""


def _prereview_prompt(item: RoadmapItem, summary: str, artifacts: dict[str, str], decisions: str = "") -> str:
    parts = [f"--- {path} ---\n{text.strip()}" for path, text in artifacts.items()]
    return _sources_block(item, summary, decisions) + "CHANGE PROPOSTA:\n" + "\n\n".join(parts)


def _validate_prereview(data: Any) -> PreReview:
    if not isinstance(data, dict) or not isinstance(data.get("divergencias", []), list):
        raise ValueError("objeto com 'veredito' e 'divergencias' esperado")
    divs = []
    for d in data.get("divergencias") or []:
        if not isinstance(d, dict) or d.get("tipo") not in DIVERGENCE_TYPES:
            raise ValueError(f"divergência com tipo inválido: {d!r}")
        divs.append({"tipo": d["tipo"], "trecho": str(d.get("trecho", "")), "referencia": str(d.get("referencia", ""))})
    verdict = data.get("veredito")
    if verdict not in ("alinhada", "divergente"):
        raise ValueError("'veredito' precisa ser 'alinhada' ou 'divergente'")
    # O veredito segue a lista: com divergência, é "divergente".
    return PreReview("divergente" if divs else "alinhada", divs)
