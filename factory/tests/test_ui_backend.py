"""Backend da interface local (spec factory-ui), com a API do langgraph dev simulada."""

import json
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from factory import gitops
from factory import sandbox as sbx
from factory.cli import main as cli_main
from factory.sandbox import clone_target
from factory.ui import chat
from factory.ui.app import create_app

GRAPH = json.loads((Path(__file__).parent / "fixtures" / "langgraph" / "graph.json").read_text())
PORT = 8710
BASE = f"http://127.0.0.1:{PORT}"
POST_HEADERS = {"X-Factory-UI": "1"}
ITEM = "---\nid: item-1\ntitle: Marcar tarefa\n---\n\nAdicionar done.\n"


def hist(*nexts):
    """Histórico do mais novo para o mais antigo."""
    return [{"next": list(n)} for n in nexts]


BASE_VALUES = {"item": ITEM, "run_id": "r1", "item_dados": {"id": "item-1", "title": "Marcar tarefa"},
               "etapa": "apply", "gasto": {"dev": 0.01, "review": 0.002}, "sessao_dev": "ses_dev", "branch": "factory/r1"}

SCENARIOS = {
    "andamento": {
        "thread": {"thread_id": "andamento", "status": "busy", "values": BASE_VALUES, "interrupts": {}},
        "state": {"next": ["dev_acompanhar"], "tasks": [{"name": "dev_acompanhar", "interrupts": []}], "values": BASE_VALUES},
        "history": hist(["dev_acompanhar"], ["dev_enviar"], ["dev_preparar"], ["provisionar"], ["validar_entrada"], ["__start__"]),
    },
    "pausa": {
        "thread": {"thread_id": "pausa", "status": "interrupted", "values": {**BASE_VALUES, "etapa": "propose"},
                   "interrupts": {"task1": [{"value": {"tipo": "aprovacao_specs"}, "id": "i1"}]}},
        "state": {"next": ["humano_specs"], "values": {**BASE_VALUES, "etapa": "propose"},
                  "tasks": [{"name": "humano_specs", "interrupts": [{"value": {"tipo": "aprovacao_specs", "contexto": {"change": "c"},
                                                                         "respostas_aceitas": [], "exemplo": {}}, "id": "i1"}]}]},
        "history": hist(["humano_specs"], ["produto_prerevisao"], ["commit"], ["dev_acompanhar"], ["validar_entrada"], ["__start__"]),
    },
    "encerrada": {
        "thread": {"thread_id": "encerrada", "status": "idle", "values": {**BASE_VALUES, "estado_final": "pronta para integrar"},
                   "interrupts": {}},
        "state": {"next": [], "tasks": [], "values": {**BASE_VALUES, "estado_final": "pronta para integrar"}},
        "history": hist([], ["encerrar"], ["entregar"], ["revisor_acompanhar"], ["validar_entrada"], ["__start__"]),
    },
    "erro": {
        "thread": {"thread_id": "erro", "status": "error", "values": BASE_VALUES, "interrupts": {}, "error": "boom"},
        "state": {"next": ["dev_acompanhar"], "tasks": [], "values": BASE_VALUES},
        "history": hist(["dev_acompanhar"], ["dev_enviar"], ["__start__"]),
    },
}


class FakeLangGraph:
    def __init__(self, scenarios=SCENARIOS):
        self.scenarios = scenarios
        self.runs: list[tuple[str, dict]] = []
        self.created = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else {}
        if path == "/assistants/search":
            return httpx.Response(200, json=[{"assistant_id": "a1", "graph_id": "frente"}])
        if path == "/assistants/a1/graph":
            return httpx.Response(200, json=GRAPH)
        if path == "/threads/search":
            return httpx.Response(200, json=[s["thread"] for s in self.scenarios.values()])
        if path == "/threads" and method == "POST":
            self.created += 1
            return httpx.Response(200, json={"thread_id": f"nova{self.created}"})
        parts = path.strip("/").split("/")
        tid = parts[1]
        if len(parts) == 3 and parts[2] == "runs":
            self.runs.append((tid, body))
            return httpx.Response(200, json={"run_id": "run1"})
        sc = self.scenarios.get(tid)
        if sc is None:
            return httpx.Response(404, json={"detail": "not found"})
        if len(parts) == 2:
            return httpx.Response(200, json=sc["thread"])
        if parts[2] == "state":
            return httpx.Response(200, json=sc["state"])
        if parts[2] == "history":
            return httpx.Response(200, json=sc["history"])
        return httpx.Response(404)


@pytest.fixture
def fake():
    return FakeLangGraph()


@pytest.fixture
def runs(tmp_path):
    d = tmp_path / "runs"
    (d / "r1").mkdir(parents=True)
    return d


def client(fake, runs, *, dev=False, dist=None, diff_limit=400_000):
    app = create_app(langgraph_url="http://lg", runs_dir=runs, dist_dir=dist, port=PORT, dev=dev,
                     transport=httpx.MockTransport(fake), diff_limit=diff_limit)
    return TestClient(app, base_url=BASE)


# --- comando e grafo (2.1) ------------------------------------------------------------------------

def test_graph_endpoint(fake, runs):
    data = client(fake, runs).get("/api/grafo").json()
    ids = {n["id"]: n["papel"] for n in data["nos"]}
    assert len(ids) == 21 and ids["dev_acompanhar"] == "dev" and ids["humano_specs"] == "humano"
    assert ids["revisor_enviar"] == "revisor" and ids["produto_prerevisao"] == "produto" and ids["commit"] == "sistema"
    assert any(a["condicional"] for a in data["arestas"])


def test_ui_command_requires_build(monkeypatch, tmp_path, capsys):
    import factory.cli as cli

    monkeypatch.setattr(cli, "UI_DIST", tmp_path / "sem-dist")
    assert cli_main(["ui"]) == 2
    assert "npm --prefix factory/ui run build" in capsys.readouterr().err


def test_serves_spa_files(fake, runs, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>fabrica</html>")
    assert "fabrica" in client(fake, runs, dist=dist).get("/").text


def test_langgraph_down_is_502(runs):
    def down(request):
        raise httpx.ConnectError("recusado")

    r = client(down, runs).get("/api/frentes")
    assert r.status_code == 502 and "fora do ar" in r.json()["erro"]


# --- proteções (2.2) ------------------------------------------------------------------------------

def test_foreign_host_is_refused(fake, runs):
    c = client(fake, runs)
    assert c.get("/api/frentes", headers={"Host": "malicioso.example:8710"}).status_code == 403
    assert c.get("/api/frentes", headers={"Host": f"localhost:{PORT}"}).status_code == 200


def test_post_without_header_or_from_other_site_is_refused(fake, runs):
    c = client(fake, runs)
    body = {"item": ITEM, "repositorio": "/tmp/x"}
    assert c.post("/api/frentes", json=body).status_code == 403
    r = c.post("/api/frentes", json=body, headers={**POST_HEADERS, "Origin": "https://malicioso.example"})
    assert r.status_code == 403
    assert fake.created == 0 and fake.runs == []
    assert c.post("/api/frentes", json=body, headers={**POST_HEADERS, "Origin": BASE}).status_code == 201


def test_no_cors_headers_and_dev_origin_only_with_flag(fake, runs):
    c = client(fake, runs)
    r = c.get("/api/frentes")
    assert not any(h.lower().startswith("access-control") for h in r.headers)
    body = {"item": ITEM, "repositorio": "/tmp/x"}
    vite = {**POST_HEADERS, "Origin": "http://localhost:5173"}
    assert c.post("/api/frentes", json=body, headers=vite).status_code == 403
    assert client(fake, runs, dev=True).post("/api/frentes", json=body, headers=vite).status_code == 201


# --- lista e visão da frente (2.3) ----------------------------------------------------------------

def test_front_list(fake, runs):
    fronts = {f["thread_id"]: f for f in client(fake, runs).get("/api/frentes").json()}
    assert fronts["andamento"]["estado"] == "em_andamento" and fronts["andamento"]["etapa"] == "apply"
    assert fronts["pausa"]["estado"] == "em_pausa" and fronts["pausa"]["pausa"] == "aprovacao_specs"
    assert fronts["encerrada"]["estado"] == "encerrada" and fronts["encerrada"]["estado_final"] == "pronta para integrar"
    assert fronts["erro"]["estado"] == "erro"
    assert fronts["andamento"]["titulo"] == "Marcar tarefa" and fronts["andamento"]["gasto_usd"] == 0.012


def test_running_front_node_states(fake, runs):
    d = client(fake, runs).get("/api/frentes/andamento").json()
    assert d["nos"]["dev_acompanhar"] == "em_execucao"
    assert d["nos"]["dev_enviar"] == "visitado" and d["nos"]["validar_entrada"] == "visitado"
    assert d["nos"]["humano_specs"] == "nao_visitado" and d["interrupcao"] is None


def test_paused_front(fake, runs):
    d = client(fake, runs).get("/api/frentes/pausa").json()
    assert d["estado"] == "em_pausa" and d["nos"]["humano_specs"] == "em_pausa"
    assert d["interrupcao"]["no"] == "humano_specs" and d["interrupcao"]["tipo"] == "aprovacao_specs"
    assert d["interrupcao"]["id"] == "i1"  # muda a cada pausa nova, mesmo com o mesmo conteúdo
    assert d["nos"]["produto_prerevisao"] == "visitado"


def test_ended_and_error_fronts(fake, runs):
    c = client(fake, runs)
    ended = c.get("/api/frentes/encerrada").json()
    assert ended["estado"] == "encerrada" and ended["nos"]["encerrar"] == "final" and ended["nos"]["entregar"] == "visitado"
    err = c.get("/api/frentes/erro").json()
    assert err["estado"] == "erro" and err["erro"] == "boom" and err["nos"]["dev_acompanhar"] == "erro"


# --- iniciar e responder (2.4) --------------------------------------------------------------------

def test_start_front_sends_input(fake, runs):
    r = client(fake, runs).post("/api/frentes", headers=POST_HEADERS,
                                json={"item": ITEM, "resumo_decisoes": "x", "repositorio": "/tmp/alvo"})
    assert r.status_code == 201 and r.json()["thread_id"] == "nova1"
    tid, body = fake.runs[0]
    assert tid == "nova1" and body["assistant_id"] == "frente"
    assert body["input"] == {"item": ITEM, "resumo_decisoes": "x", "repositorio": "/tmp/alvo"}


def test_start_front_requires_item_and_repo(fake, runs):
    r = client(fake, runs).post("/api/frentes", headers=POST_HEADERS, json={"item": "", "repositorio": ""})
    assert r.status_code == 400 and fake.runs == []


def test_answer_resumes_with_command(fake, runs):
    c = client(fake, runs)
    r = c.post("/api/frentes/pausa/resposta", headers=POST_HEADERS, json={"resposta": {"decisao": "aprovar"}})
    assert r.status_code == 202
    assert fake.runs[0] == ("pausa", {"assistant_id": "frente", "command": {"resume": {"decisao": "aprovar"}}})
    r = c.post("/api/frentes/andamento/resposta", headers=POST_HEADERS, json={"resposta": {}})
    assert r.status_code == 409 and len(fake.runs) == 1


# --- chat (2.5) -----------------------------------------------------------------------------------

def ev(etype, **props):
    return {"type": etype, "properties": props}


def write_events(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def events_for(sid, step="propose", text="olá"):
    return [
        {"step": step, "event": ev("message.updated", sessionID=sid, info={"id": "msg_2", "role": "assistant", "sessionID": sid})},
        {"step": step, "event": ev("message.part.updated", sessionID=sid, part={"id": "p1", "messageID": "msg_2", "type": "text", "text": "ol", "sessionID": sid})},
        {"step": step, "event": ev("message.part.updated", sessionID=sid, part={"id": "p2", "messageID": "msg_2", "type": "tool", "tool": "bash", "state": {"status": "completed", "input": {"command": "pytest -q"}}, "sessionID": sid})},
        {"step": step, "event": ev("message.part.updated", sessionID=sid, part={"id": "p1", "messageID": "msg_2", "type": "text", "text": text, "sessionID": sid})},
        {"step": step, "event": ev("message.part.updated", sessionID=sid, part={"id": "p3", "messageID": "msg_2", "type": "reasoning", "text": "pensando", "sessionID": sid})},
    ]


def test_chat_from_events_uses_last_version_of_each_part(fake, runs):
    write_events(runs / "r1" / "events.jsonl", events_for("ses_dev"))
    data = client(fake, runs).get("/api/frentes/andamento/chat/dev").json()
    assert data["fonte"] == "eventos"
    partes = data["mensagens"][0]["partes"]
    assert partes[0] == {"tipo": "texto", "texto": "olá"}
    assert partes[1]["tipo"] == "ferramenta" and partes[1]["resumo"] == "pytest -q"
    assert len(partes) == 2  # raciocínio fica de fora


def test_chat_prefers_transcript_over_events(fake, runs):
    write_events(runs / "r1" / "events.jsonl", events_for("ses_dev"))
    (runs / "r1" / "sessoes").mkdir()
    (runs / "r1" / "sessoes" / "dev.json").write_text(json.dumps({"sessao": "ses_dev", "mensagens": [
        {"info": {"id": "msg_1", "role": "user"}, "parts": [{"type": "text", "text": "/opsx-propose item"}]},
        {"info": {"id": "msg_2", "role": "assistant"}, "parts": [
            {"type": "tool", "tool": "question", "state": {"input": {"questions": [{"question": "Níveis?", "options": [{"label": "3"}]}]}}}]},
    ]}))
    data = client(fake, runs).get("/api/frentes/andamento/chat/dev").json()
    assert data["fonte"] == "transcricao"
    assert data["mensagens"][0]["papel"] == "user"
    assert data["mensagens"][1]["partes"][0] == {"tipo": "pergunta", "perguntas": [{"pergunta": "Níveis?", "opcoes": ["3"]}]}


def test_live_sandbox_chat_has_no_credentials(fake, runs, monkeypatch):
    secret = {"run_id": "r1", "container": "c", "port": 1, "password": "SENHA-SECRETA", "branch": "factory/r1",
              "keys": {"dev": "sk-dev-SECRETA", "review": "sk-rev-SECRETA", "product": "sk-prod-SECRETA"}, "models": {}}
    (runs / "r1" / sbx.SANDBOX_FILE).write_text(json.dumps(secret))
    seen = {}

    def fake_messages(info, sid, timeout=10):
        seen["auth"] = info.password
        return [{"info": {"id": "msg_9", "role": "assistant", "sessionID": sid},
                 "parts": [{"type": "text", "text": "ao vivo"}]}]

    monkeypatch.setattr(sbx, "session_messages", fake_messages)
    c = client(fake, runs)
    r = c.get("/api/frentes/andamento/chat/dev")
    assert r.json()["fonte"] == "sandbox" and r.json()["mensagens"][0]["partes"][0]["texto"] == "ao vivo"
    assert seen["auth"] == "SENHA-SECRETA"  # usada no backend...
    everything = "".join(c.get(u).text for u in ("/api/frentes/andamento/chat/dev", "/api/frentes/andamento",
                                                  "/api/frentes", "/api/frentes/andamento/relatorio"))
    assert "SECRETA" not in everything  # ...e nunca enviada ao navegador


def test_live_sandbox_down_falls_back(fake, runs, monkeypatch):
    (runs / "r1" / sbx.SANDBOX_FILE).write_text(json.dumps(
        {"run_id": "r1", "container": "c", "port": 1, "password": "x", "branch": "b", "keys": {}, "models": {}}))
    write_events(runs / "r1" / "events.jsonl", events_for("ses_dev"))

    def down(info, sid, timeout=10):
        raise httpx.ConnectError("parado")

    monkeypatch.setattr(sbx, "session_messages", down)
    assert client(fake, runs).get("/api/frentes/andamento/chat/dev").json()["fonte"] == "eventos"


def test_reviewer_rounds_from_state_or_events(fake, runs):
    write_events(runs / "r1" / "events.jsonl", events_for("ses_rev1", "revisao", "volta 1") + events_for("ses_rev2", "revisao", "volta 2"))
    assert chat.reviewer_sessions({}, runs / "r1") == {1: "ses_rev1", 2: "ses_rev2"}
    assert chat.reviewer_sessions({"sessoes_revisor": [{"volta": 1, "sessao": "x"}]}, runs / "r1") == {1: "x"}
    c = client(fake, runs)
    assert c.get("/api/frentes/andamento").json()["sessoes"]["revisor"] == [1, 2]
    msg = c.get("/api/frentes/andamento/chat/revisor-2").json()["mensagens"][0]["partes"][0]["texto"]
    assert msg == "volta 2"
    assert c.get("/api/frentes/andamento/chat/fulano").status_code == 404


def test_product_chat_from_state(fake, runs):
    values = {**BASE_VALUES,
              "perguntas_registro": [{"etapa": "propose", "perguntas": [
                  {"pergunta": "Níveis?", "resposta": ["3"], "origem": "humano"},
                  {"pergunta": "Padrão?", "resposta": ["media"], "origem": "Agente de Produto", "fonte": "resumo", "citacao": "c"}]}],
              "prerevisao": {"verdict": "divergente", "divergences": [{"tipo": "fora_do_escopo", "trecho": "x"}]}}
    fake.scenarios["andamento"]["state"]["values"] = values
    data = client(fake, runs).get("/api/frentes/andamento/chat/produto").json()
    assert [q["origem"] for q in data["perguntas"]] == ["humano", "Agente de Produto"]
    assert data["prerevisao"]["verdict"] == "divergente"


# --- relatório e diff (2.6) -----------------------------------------------------------------------

def test_report_endpoint(fake, runs):
    c = client(fake, runs)
    assert c.get("/api/frentes/encerrada/relatorio").json() == {"existe": False}
    (runs / "r1" / "report.md").write_text("# Frente r1\n")
    (runs / "r1" / "report.json").write_text('{"estado_final": "pronta para integrar"}')
    data = c.get("/api/frentes/encerrada/relatorio").json()
    assert data["existe"] and data["markdown"].startswith("# Frente") and data["dados"]["estado_final"]


@pytest.fixture
def front_clone(tmp_path, runs):
    repo = tmp_path / "alvo"
    assert cli_main(["toy-repo", str(repo)]) == 0
    ws = runs / "r1" / "workspace"
    clone_target(repo, ws, "factory/r1")
    (ws / "todo" / "done.py").write_text("x = 1\n" * 50)
    (ws / "README.md").write_text("mudou\n")
    gitops.commit_step(ws, "apply", "add-done")
    return ws


def test_diff_per_file(fake, runs, front_clone):
    d = client(fake, runs).get("/api/frentes/encerrada/diff").json()
    assert d["disponivel"] and not d["truncado"]
    files = {f["arquivo"]: f for f in d["arquivos"]}
    assert set(files) == {"README.md", "todo/done.py"}
    assert files["todo/done.py"]["adicionadas"] == 50 and "+x = 1" in files["todo/done.py"]["patch"]


def test_diff_truncated(fake, runs, front_clone):
    d = client(fake, runs, diff_limit=200).get("/api/frentes/encerrada/diff").json()
    assert d["truncado"] is True
    assert any(f["patch"] is None for f in d["arquivos"])
    assert len(d["arquivos"]) == 2  # a lista de arquivos vem inteira


def test_diff_without_clone(fake, runs):
    d = client(fake, runs).get("/api/frentes/encerrada/diff").json()
    assert d["disponivel"] is False and "clone" in d["motivo"]
