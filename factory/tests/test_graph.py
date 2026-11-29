"""Grafo da frente com fakes, InMemorySaver e Command(resume=...) (spec front-graph, product-agent, change-review)."""

import json
import shutil

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from factory import gitops
from factory.graph.build import build_graph
from factory.graph.nodes import make_nodes
from factory.product import PreReview
from factory.session import RESUME_TEXT

from graph_support import (
    CHANGE,
    QUESTIONS3,
    FakeDeps,
    FakeProduct,
    FakeServer,
    adjusts,
    answer,
    applies,
    make_target,
    proposes,
    touches,
    verdict_text,
)

pytestmark = pytest.mark.skipif(shutil.which("openspec") is None, reason="CLI openspec não instalado")

ITEM = "---\nid: item-1\ntitle: Marcar tarefa como concluída\n---\n\nAdicionar o comando `done <id>`.\n"
APPROVED = ("text", verdict_text("aprovada"))
RETURNED = ("text", verdict_text("devolvida", blocking=1))


class Front:
    """Uma frente em teste: grafo + checkpointer + servidor falso."""

    def __init__(self, tmp_path, script, product=None, *, trivial=""):
        self.tmp = tmp_path
        self.repo = make_target(tmp_path, trivial=trivial)
        self.server = FakeServer(script=script)
        self.product = product or FakeProduct()
        self.saver = InMemorySaver()
        self.config = {"configurable": {"thread_id": "t1"}}
        self.graph = build_graph(FakeDeps(self.server, tmp_path / "runs", self.product), checkpointer=self.saver)

    def start(self, item=ITEM, summary="", repo=None):
        return self.graph.invoke({"item": item, "resumo_decisoes": summary, "repositorio": str(repo or self.repo)}, self.config)

    def resume(self, value):
        return self.graph.invoke(Command(resume=value), self.config)

    def restart(self):
        """Simula o reinício do servidor do grafo: grafo e deps novos, mesmo checkpointer e mesmo 'servidor'."""
        self.graph = build_graph(FakeDeps(self.server, self.tmp / "runs", self.product), checkpointer=self.saver)

    def interrupt(self, out):
        intr = out.get("__interrupt__")
        return intr[0].value if intr else None

    def state(self):
        return self.graph.get_state(self.config).values


def report(out):
    return json.loads((__import__("pathlib").Path(out["run_dir"]) / "report.json").read_text())


# --- entrada (9.2) ------------------------------------------------------------------------------

def test_invalid_item_fails_without_provisioning(tmp_path):
    f = Front(tmp_path, {})
    out = f.start(item="---\nid: x\n---\n\n")
    assert out["estado_final"] == "falha" and "title" in out["causa"]
    assert f.server.provisioned == [] and f.server.torn_down == []
    assert report(out)["estado_final"] == "falha"


def test_repo_without_openspec_points_to_init(tmp_path):
    plain = tmp_path / "sem-openspec"
    plain.mkdir()
    gitops.git(plain, "init", "-q")
    (plain / "f").write_text("x")
    gitops.git(plain, "add", "-A")
    gitops.git(plain, *gitops.GIT_IDENTITY, "commit", "-q", "-m", "x")
    f = Front(tmp_path, {})
    out = f.start(repo=plain)
    assert out["estado_final"] == "falha" and "openspec init" in out["causa"]
    assert f.server.provisioned == []


# --- caminho feliz, aprovação e progresso (9.3, 9.5) -------------------------------------------

def test_happy_path_ready_to_integrate(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)], "revisao": [APPROVED]})
    out = f.start(summary="decisões")
    pending = f.interrupt(out)
    assert pending["tipo"] == "aprovacao_specs"
    assert pending["contexto"]["change"] == CHANGE
    assert "specs/todo-cli/spec.md" in pending["contexto"]["specs"]
    assert pending["contexto"]["prerevisao"]["verdict"] == "alinhada"
    assert [k.split(":")[1] for k in f.server.keys()] == ["propose"]  # sem apply antes da aprovação
    assert "decisões" in f.server.sent[0][2] and "ferramenta de pergunta" in f.server.sent[0][2]

    out = f.resume({"decisao": "aprovar"})
    assert out["estado_final"] == "pronta para integrar"
    assert [k.split(":")[1] for k in f.server.keys()] == ["propose", "apply", "revisao"]
    review_send = f.server.sent[2]
    assert review_send[3]["providerID"] == "litellm-review"
    assert review_send[4] == {"edit": False, "write": False, "apply_patch": False}
    branch = out["branch"]
    assert gitops.git(f.repo, "log", "--format=%s", f"main..{branch}").stdout.splitlines() == [
        f"factory(apply): {CHANGE}", f"factory(propose): {CHANGE}"]
    assert f.server.torn_down == [out["run_id"]]
    r = report(out)
    assert [s["etapa"] for s in r["etapas"]] == ["propose", "apply", "revisao"]
    assert r["gasto_usd"] == {"dev": 0.01, "review": 0.002, "product": 0.001}
    assert "pronta para integrar" in (tmp_path / "runs" / out["run_id"] / "report.md").read_text()


def test_progress_is_streamed(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)]})
    chunks = list(f.graph.stream({"item": ITEM, "resumo_decisoes": "", "repositorio": str(f.repo)}, f.config,
                                 stream_mode="custom"))
    assert {"etapa": "propose", "tipo": "ferramenta", "ferramenta": "bash"} in chunks


def test_adjust_goes_back_to_dev_and_asks_again(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "ajuste": [("ok", adjusts)], "apply": [("ok", applies)],
                         "revisao": [APPROVED]},
              FakeProduct(prereviews=[PreReview("divergente", [{"tipo": "fora_do_escopo", "trecho": "x", "referencia": "-"}]),
                                      PreReview("alinhada", [])]))
    first = f.interrupt(f.start())
    assert first["contexto"]["prerevisao"]["verdict"] == "divergente"  # informa, não decide

    invalid = f.interrupt(f.resume({"decisao": "ajustar"}))  # sem orientação: recusada
    assert invalid["tipo"] == "aprovacao_specs" and "orientação" in invalid["resposta_recusada"]

    second = f.interrupt(f.resume({"decisao": "ajustar", "orientacao": "registre o ajuste no design"}))
    assert second["tipo"] == "aprovacao_specs"
    assert second["contexto"]["prerevisao"]["verdict"] == "alinhada"
    assert "registre o ajuste no design" in f.product.decisions_seen[-1]  # orientação vira fonte da nova pré-revisão
    adjust_text = f.server.sent[1][2]
    assert "registre o ajuste no design" in adjust_text and f.server.sent[1][0] == f.server.sent[0][0]  # mesma sessão
    out = f.resume({"decisao": "aprovar"})
    assert out["estado_final"] == "pronta para integrar"
    assert "factory(ajuste)" in gitops.git(f.repo, "log", "--format=%s", out["branch"]).stdout


def test_reject_abandons_without_apply(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)]})
    f.start()
    out = f.resume({"decisao": "rejeitar"})
    assert out["estado_final"] == "abandonada"
    assert all(":apply:" not in k for k in f.server.keys())
    assert not gitops.branch_exists(f.repo, out["branch"])
    assert report(out)["estado_final"] == "abandonada"
    assert f.server.torn_down == [out["run_id"]]


def test_invalid_decision_keeps_interrupt(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)]})
    f.start()
    again = f.interrupt(f.resume({"decisao": "talvez"}))
    assert again["tipo"] == "aprovacao_specs" and "aprovar" in again["resposta_recusada"]
    assert all(":apply:" not in k for k in f.server.keys())


# --- perguntas (9.4) ------------------------------------------------------------------------------

def test_question_answered_by_product_without_interrupt(tmp_path):
    one = {"id": "que_7", "questions": [QUESTIONS3["questions"][1]]}
    product = FakeProduct(answers=[[answer("responder", ["media"], "fica com prioridade media", "resumo")]])
    f = Front(tmp_path, {"propose": [("question", one), ("ok", proposes)]}, product)
    pending = f.interrupt(f.start())
    assert pending["tipo"] == "aprovacao_specs"  # a pergunta não parou a frente
    assert f.server.answers == [(f.server.sent[0][0], "que_7", [["media"]])]
    registro = f.state()["perguntas_registro"][0]["perguntas"][0]
    assert registro["origem"] == "Agente de Produto" and registro["fonte"] == "resumo"


def test_mixed_batch_single_interrupt_and_delivery_in_order(tmp_path):
    product = FakeProduct(answers=[[answer("responder", ["Três"], "três níveis", "resumo"),
                                    answer("escalar", reason="o resumo não fala de padrão"),
                                    answer("responder", ["Não"], "não editar", "item")]])
    f = Front(tmp_path, {"propose": [("question", QUESTIONS3), ("ok", proposes)]}, product)
    pending = f.interrupt(f.start())
    assert pending["tipo"] == "pergunta"
    view = pending["contexto"]["perguntas"]
    assert [q["situacao"] for q in view] == ["respondida pelo Agente de Produto", "aguardando você",
                                            "respondida pelo Agente de Produto"]
    assert view[1]["motivo_escalada"] == "o resumo não fala de padrão"

    wrong = f.interrupt(f.resume({"respostas": [["a"], ["b"]]}))
    assert wrong["tipo"] == "pergunta" and "exatamente 1" in wrong["resposta_recusada"]
    assert f.server.answers == []

    after = f.interrupt(f.resume({"respostas": [["media"]]}))
    assert after["tipo"] == "aprovacao_specs"
    assert f.server.answers[0][1:] == ("que_1", [["Três"], ["media"], ["Não"]])
    origins = [q["origem"] for q in f.state()["perguntas_registro"][0]["perguntas"]]
    assert origins == ["Agente de Produto", "humano", "Agente de Produto"]
    # a pré-revisão recebe a sua resposta como fonte; as do Produto não
    prereview_sources = product.decisions_seen[-1]
    assert "Padrão?" in prereview_sources and "media" in prereview_sources
    assert "Níveis?" not in prereview_sources


def test_escalated_closed_question_only_accepts_options(tmp_path):
    product = FakeProduct(answers=[[answer("responder", ["Três"], "c", "resumo"), answer("responder", ["m"], "c", "resumo"),
                                    answer("escalar", reason="sem fonte")]])
    f = Front(tmp_path, {"propose": [("question", QUESTIONS3), ("ok", proposes)]}, product)
    f.start()
    bad = f.interrupt(f.resume({"respostas": [["Talvez"]]}))
    assert "só aceita as opções" in bad["resposta_recusada"]
    assert f.interrupt(f.resume({"respostas": ["Sim"]}))["tipo"] == "aprovacao_specs"


# --- revisão (9.6, 8.2) ---------------------------------------------------------------------------

def test_review_approves_on_second_round(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)], "correcao": [("ok", touches)],
                         "revisao": [RETURNED, APPROVED]})
    f.start()
    out = f.resume({"decisao": "aprovar"})
    assert out["estado_final"] == "pronta para integrar"
    reviews = [h for h in out["historico"] if h["tipo"] == "revisao"]
    assert [r["resultado"] for r in reviews] == ["devolvida", "aprovada"]
    correction = next(s for s in f.server.sent if ":correcao:" in s[1])
    assert "bloqueante 0" in correction[2] and correction[0] == f.server.sent[0][0]  # mesma sessão do Dev
    assert "factory(correcao)" in gitops.git(f.repo, "log", "--format=%s", out["branch"]).stdout
    assert len({s[0] for s in f.server.sent if ":revisao:" in s[1]}) == 2  # uma sessão nova por volta


def _three_returns(tmp_path, **kw):
    return Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)],
                            "correcao": [("ok", touches), ("ok", touches), ("ok", touches)],
                            "revisao": [RETURNED, RETURNED, RETURNED, APPROVED]}, **kw)


def test_review_exhausted_waits_for_human(tmp_path):
    f = _three_returns(tmp_path)
    f.start()
    pending = f.interrupt(f.resume({"decisao": "aprovar"}))
    assert pending["tipo"] == "revisao_esgotada" and pending["contexto"]["voltas"] == 3
    assert sum(1 for k in f.server.keys() if ":revisao:" in k) == 3  # nenhuma quarta revisão
    out = f.resume({"decisao": "aceitar"})
    assert out["estado_final"] == "pronta para integrar"


def test_review_exhausted_one_more_round(tmp_path):
    f = _three_returns(tmp_path)
    f.start()
    f.resume({"decisao": "aprovar"})
    out = f.resume({"decisao": "mais_uma_volta", "orientacao": "só o bloqueante"})
    assert out["estado_final"] == "pronta para integrar"
    last_fix = [s for s in f.server.sent if ":correcao:" in s[1]][-1]
    assert "só o bloqueante" in last_fix[2]
    assert sum(1 for k in f.server.keys() if ":revisao:" in k) == 4


def test_review_exhausted_abandon(tmp_path):
    f = _three_returns(tmp_path)
    f.start()
    f.resume({"decisao": "aprovar"})
    out = f.resume({"decisao": "abandonar"})
    assert out["estado_final"] == "abandonada"


def test_missing_verdict_retries_once_then_uses_valid(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)],
                         "revisao": [("text", "terminei, tudo certo"), APPROVED]})
    f.start()
    out = f.resume({"decisao": "aprovar"})
    assert out["estado_final"] == "pronta para integrar"
    retry = [s for s in f.server.sent if s[1].endswith(":veredito")]
    assert len(retry) == 1 and "veredito válido" in retry[0][2]
    assert [h for h in out["historico"] if h["tipo"] == "revisao"][0]["nova_tentativa_veredito"] is True


def test_missing_verdict_twice_is_step_failure(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)],
                         "revisao": [("text", "sem json"), ("text", "de novo sem json")]})
    f.start()
    pending = f.interrupt(f.resume({"decisao": "aprovar"}))
    assert pending["tipo"] == "falha_etapa" and pending["contexto"]["etapa"] == "revisao"
    assert pending["contexto"]["resultado"] == "veredito_invalido"


def test_reviewer_edits_are_discarded(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)],
                         "revisao": [("edit_and_text", verdict_text("aprovada"))]})
    f.start()
    out = f.resume({"decisao": "aprovar"})
    review = [h for h in out["historico"] if h["tipo"] == "revisao"][0]
    assert "todo/__init__.py" in review["aviso"]
    assert not gitops.is_dirty(tmp_path / "runs" / out["run_id"] / "workspace")


def test_trivial_fix_committed_before_review(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)], "revisao": [APPROVED]},
              trivial="printf '\\n' >> README.md")
    f.start()
    out = f.resume({"decisao": "aprovar"})
    assert "factory(trivial)" in gitops.git(f.repo, "log", "--format=%s", out["branch"]).stdout


# --- falha de etapa e entrega (9.7) --------------------------------------------------------------

def test_failure_retry_continues_same_session(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("incompleta", "tarefas de x: 1/2 feitas"), ("ok", applies)],
                         "revisao": [APPROVED]})
    f.start()
    pending = f.interrupt(f.resume({"decisao": "aprovar"}))
    assert pending["tipo"] == "falha_etapa" and pending["contexto"]["etapa"] == "apply"
    assert "1/2" in pending["contexto"]["causa"]
    out = f.resume({"decisao": "tentar_de_novo", "orientacao": "termine a tarefa 1.2"})
    assert out["estado_final"] == "pronta para integrar"
    retry = [s for s in f.server.sent if ":apply:" in s[1]][-1]
    assert retry[2].startswith(RESUME_TEXT) and "termine a tarefa 1.2" in retry[2]
    assert retry[0] == f.server.sent[0][0]


def test_budget_exhausted_is_reported_as_cause(tmp_path):
    f = Front(tmp_path, {"propose": [("erro", "APIError: Budget has been exceeded!")]})
    pending = f.interrupt(f.start())
    assert pending["tipo"] == "falha_etapa" and pending["contexto"]["orcamento_esgotado"] is True
    out = f.resume({"decisao": "abandonar"})
    assert out["estado_final"] == "falha" and "Budget" in out["causa"]
    assert f.server.torn_down == [out["run_id"]]


def test_send_node_rerun_does_not_duplicate(tmp_path):
    server = FakeServer()
    nodes = make_nodes(FakeDeps(server, tmp_path / "runs"))
    state = {"run_id": "r1", "sessao_dev": "ses_1", "etapa": "propose", "envio": {"chave": "r1:propose:1", "texto": "x"}}
    nodes["dev_enviar"](state)
    nodes["dev_enviar"](state)  # reexecução (ex.: reinício antes do checkpoint)
    assert server.keys() == ["r1:propose:1"]


# --- reinício (9.8) ------------------------------------------------------------------------------

def test_restart_resumes_paused_front_without_resending(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)], "revisao": [APPROVED]})
    assert f.interrupt(f.start())["tipo"] == "aprovacao_specs"

    f.restart()
    assert f.graph.get_state(f.config).next == ("humano_specs",)
    out = f.resume({"decisao": "aprovar"})

    assert out["estado_final"] == "pronta para integrar"
    assert sum(1 for k in f.server.keys() if ":propose:" in k) == 1
    assert f.server.provisioned == [out["run_id"]]


# --- sessões e transcrição (add-local-ui, grupo 1) ------------------------------------------------

def test_three_review_rounds_leave_three_reviewer_sessions(tmp_path):
    f = _three_returns(tmp_path)
    f.start()
    f.resume({"decisao": "aprovar"})
    f.resume({"decisao": "aceitar"})
    sessions = f.state()["sessoes_revisor"]
    assert [s["volta"] for s in sessions] == [1, 2, 3]
    assert len({s["sessao"] for s in sessions}) == 3


def test_redone_review_round_is_recorded(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)],
                         "revisao": [("text", "sem json"), ("text", "de novo"), APPROVED]})
    f.start()
    f.resume({"decisao": "aprovar"})  # veredito inválido duas vezes: falha de etapa
    out = f.resume({"decisao": "tentar_de_novo"})
    assert out["estado_final"] == "pronta para integrar"
    assert [s["volta"] for s in out["sessoes_revisor"]] == [1, 1]


def test_transcripts_saved_before_teardown(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)], "apply": [("ok", applies)], "revisao": [APPROVED]})
    f.start()
    out = f.resume({"decisao": "aprovar"})
    folder = tmp_path / "runs" / out["run_id"] / "sessoes"
    dev = json.loads((folder / "dev.json").read_text())
    assert dev["sessao"] == out["sessao_dev"] and dev["mensagens"]
    assert (folder / "revisor-1.json").exists()
    assert f.server.transcript_order == ["transcricao", "teardown"]
    assert report(out)["transcricoes"]["gravadas"] == ["dev", "revisor-1"]


def test_lost_sandbox_transcripts_recorded_in_report(tmp_path):
    f = Front(tmp_path, {"propose": [("ok", proposes)]})
    f.server.sandbox_lost = True
    f.start()
    out = f.resume({"decisao": "rejeitar"})
    assert out["estado_final"] == "abandonada"
    r = report(out)
    assert r["transcricoes"]["falhas"] == {"dev": "sandbox não existe mais"}
    assert "não gravada: dev" in (tmp_path / "runs" / out["run_id"] / "report.md").read_text()
