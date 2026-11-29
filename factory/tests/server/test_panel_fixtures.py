"""Sequências de eventos gravadas para os testes do painel (tarefa 8.2).

Os arquivos em `panel/src/fixtures/` vêm de frentes reais no servidor de teste, com as dependências falsas.
Este teste refaz as frentes e confere que o servidor ainda emite o que está gravado: se o formato dos eventos
ou das interrupções mudar, ele falha, e os arquivos são regravados com

    FACTORY_RECORD_PANEL_FIXTURES=1 uv run --project factory pytest factory/tests/server/test_panel_fixtures.py -m postgres
"""

import json
import os
import re
import time

import pytest

import graph_support
from factory import stops
from factory.config import PANEL_DIR

from graph_support import FakeProduct, answer, applies, proposes, touches, verdict_text

pytestmark = pytest.mark.postgres

FIXTURES = PANEL_DIR / "src" / "fixtures"
APPROVED = ("text", verdict_text("aprovada"))
RETURNED = ("text", verdict_text("devolvida", blocking=1))
QUESTION = {"id": "que_1", "questions": [
    {"question": "Quantos níveis de prioridade?", "custom": True, "options": [{"label": "Três"}, {"label": "Cinco"}]},
    {"question": "Pode editar uma tarefa concluída?", "custom": False, "options": [{"label": "Sim"}, {"label": "Não"}]},
    {"question": "Qual o prefixo do identificador?", "custom": True, "options": []},
]}


@pytest.fixture
def rich_progress(monkeypatch):
    """Faz o agente falso publicar também texto e tokens, como o driver real."""
    original = graph_support.FakeDriver._behave

    def behave(self, step, check, counters, should_stop=None):
        self.progress({"etapa": step, "tipo": "texto", "texto": f"Vou trabalhar na etapa {step}."})
        self.progress({"etapa": step, "tipo": "tokens", "tokens": {"input": 1200, "output": 340, "reasoning": 0,
                                                                  "cache_read": 800, "cache_write": 0}})
        return original(self, step, check, counters, should_stop)

    monkeypatch.setattr(graph_support.FakeDriver, "_behave", behave)


def normalize(events, thread):
    """Troca o que muda a cada gravação (identificadores, horários, pastas temporárias) por valores estáveis."""
    text = json.dumps(events, ensure_ascii=False)
    values = thread["values"]
    for found, stable in ((values.get("run_dir", "\0"), "/fabrica/runs/f20260101-exemplo"),
                          (values.get("repo", "\0"), "/alvos/toy"),
                          (values.get("run_id", "\0"), "f20260101-exemplo"), (thread["thread_id"], "thread-exemplo")):
        text = text.replace(found, stable)
    events = json.loads(text)
    ids: dict[str, str] = {}

    def stable_id(kind, value):
        return ids.setdefault(value, f"{kind}-{sum(1 for v in ids.values() if v.startswith(kind)) + 1}")

    out = []
    for e in events:
        e = {k: v for k, v in e.items() if k != "channel"}
        data = e["params"]["data"]
        e["params"]["timestamp"] = 1767268800000 + e["seq"] * 1000
        if "run_id" in data:
            data["run_id"] = stable_id("run", data["run_id"])
        if e["method"] == "tasks":
            data["id"] = stable_id("task", data["id"])
            if "interrupts" in data:
                data["interrupts"] = [stable_id("intr", i) for i in data["interrupts"]]
        if e["method"] == "input.requested":
            data["interrupt_id"] = stable_id("intr", data["interrupt_id"])
        if e["method"] == "input.answered":
            data["interrupt_ids"] = [stable_id("intr", i) for i in data["interrupt_ids"]]
        out.append(e)
    return out


def check_or_record(name, content):
    path = FIXTURES / name
    rendered = json.dumps(content, ensure_ascii=False, indent=1) + "\n"
    if os.environ.get("FACTORY_RECORD_PANEL_FIXTURES") == "1":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        return
    assert path.exists(), f"falta {path}: grave com FACTORY_RECORD_PANEL_FIXTURES=1"
    assert json.loads(path.read_text(encoding="utf-8")) == content, (
        f"{name} não confere com o que o servidor emite hoje: regrave com FACTORY_RECORD_PANEL_FIXTURES=1 e rode os "
        "testes do painel")


def test_recorded_front_matches_what_the_server_emits(live, rich_progress):
    product = FakeProduct(answers=[[answer("responder", ["Três"], "o item fala em três níveis", "item"),
                                    answer("escalar", reason="o item não diz"), answer("escalar", reason="o item não diz")]])
    site = live({"propose": [("question", QUESTION), ("ok", proposes)], "apply": [("wait_stop", 30), ("ok", applies)],
                 "revisao": [APPROVED]}, product)
    t = site.start()
    question = site.pending(t)
    assert question["kind"] == "pergunta"
    site.respond(t, question["interrupt_id"], {"respostas": [["Não"], ["T-"]]})
    approval = site.pending(t)
    site.respond(t, approval["interrupt_id"], {"decisao": "talvez"})  # recusada: volta com o motivo
    refused = site.pending(t)
    assert "resposta_recusada" in refused["payload"]
    site.respond(t, refused["interrupt_id"], {"decisao": "aprovar"}, headers=site.as_user("bruno"))
    assert site.fake.waiting.wait(30)
    time.sleep(0.2)
    site.http.post(f"/runs/{site.ctx.store.active_run(t)['run_id']}/cancel")
    failure = site.pending(t)
    assert failure["payload"]["contexto"]["causa"] == "interrompida pelo operador"
    site.respond(t, failure["interrupt_id"], {"decisao": "tentar_de_novo", "orientacao": "continue de onde parou"})
    thread = site.wait(t, "idle")
    assert thread["final_state"] == "pronta para integrar"

    events = normalize(site.events(t), thread)
    assert {e["method"] for e in events} == {"lifecycle", "tasks", "custom", "input.requested", "input.answered"}
    check_or_record("frente-completa.json", events)

    payloads = {e["params"]["data"]["payload"]["tipo"]: e["params"]["data"]["payload"]
                for e in events if e["method"] == "input.requested" and "resposta_recusada" not in e["params"]["data"]["payload"]}
    assert sorted(payloads) == ["aprovacao_specs", "falha_etapa", "pergunta"]

    # A quarta interrupção (revisão esgotada) vem de outra frente, com três devoluções do Revisor.
    site2 = live_second(site)
    t2 = site2.start()
    site2.respond(t2, site2.pending(t2)["interrupt_id"], {"decisao": "aprovar"})
    exhausted = site2.pending(t2)
    assert exhausted["kind"] == "revisao_esgotada"
    payloads["revisao_esgotada"] = normalize(
        [e for e in site2.events(t2) if e["method"] == "input.requested"], site2.thread(t2))[-1]["params"]["data"]["payload"]
    payloads["aprovacao_specs_recusada"] = next(
        e["params"]["data"]["payload"] for e in events
        if e["method"] == "input.requested" and "resposta_recusada" in e["params"]["data"]["payload"])
    check_or_record("interrupcoes.json", payloads)
    stops.clear(t)


def live_second(site):
    """A mesma instância serve a segunda frente: só troca o roteiro do agente falso."""
    site.fake.script.update({"propose": [("ok", proposes)], "apply": [("ok", applies)], "correcao": [("ok", touches)] * 2,
                             "revisao": [RETURNED] * 3})
    return site
