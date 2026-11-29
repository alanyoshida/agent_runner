"""API do servidor de execuções: recorte do Agent Protocol e rotas próprias (tarefas 7.1 a 7.5; 8.1 em parte)."""

import threading
import time

import pytest

from graph_support import applies, proposes, verdict_text

pytestmark = pytest.mark.postgres

APPROVED = ("text", verdict_text("aprovada"))


def error(response, status, code, fragment=""):
    body = response.json()
    assert response.status_code == status, body
    assert body["type"] == "error" and body["error"] == code and fragment in body["message"], body
    return body


# --- threads e agentes (7.1) ----------------------------------------------------------------------------

def test_threads_create_read_search_and_agents(live):
    site = live({"propose": [("ok", proposes), ("wait_stop", 20)]})
    idle = site.http.post("/threads", json={"metadata": {"nota": "ainda não iniciada"}}).json()
    assert idle["status"] == "idle" and idle["metadata"] == {"nota": "ainda não iniciada", "created_by": "ana"}
    assert idle["interrupts"] == [] and idle["agent_id"] is None
    paused, busy = site.start(), None
    pending = site.pending(paused)
    busy = site.start()
    assert site.fake.waiting.wait(30)

    def found(status=None):
        body = {} if status is None else {"status": status}
        return [t["thread_id"] for t in site.http.post("/threads/search", json=body).json()]

    assert found("interrupted") == [paused] and found("busy") == [busy] and found("idle") == [idle["thread_id"]]
    assert set(found()) == {idle["thread_id"], paused, busy} and found("error") == []
    error(site.http.post("/threads/search", json={"status": "rodando"}), 400, "invalid_argument", "situação desconhecida")
    error(site.http.post("/threads/search", json={"limit": 0}), 400, "invalid_argument")

    thread = site.thread(paused)
    assert thread["status"] == "interrupted" and thread["agent_id"] == "frente"
    (shown,) = thread["interrupts"]
    assert shown["interrupt_id"] == pending["interrupt_id"] and shown["kind"] == "aprovacao_specs"
    assert shown["payload"]["tipo"] == "aprovacao_specs" and "proposal" in shown["payload"]["contexto"]
    assert [a["id"] for a in shown["payload"]["acoes"]] == ["aprovar", "ajustar", "rejeitar"]
    assert thread["values"]["etapa"] == "propose" and thread["summary"]["titulo"] == "Marcar tarefa como concluída"
    listed = {t["thread_id"]: t for t in site.http.post("/threads/search", json={}).json()}
    assert [i["interrupt_id"] for i in listed[paused]["interrupts"]] == [pending["interrupt_id"]]
    assert "values" not in listed[paused] and listed[paused]["summary"]["etapa"] == "propose"
    error(site.http.get("/threads/nao-existe"), 404, "invalid_argument", "thread inexistente")

    agents = site.http.post("/agents/search", json={}).json()
    assert [a["agent_id"] for a in agents] == ["frente"]
    agent = site.http.get("/agents/frente").json()
    assert agent["capabilities"]["commands"] == ["run.start", "input.respond", "state.get"]
    assert agent["capabilities"]["channels"] == ["lifecycle", "tasks", "custom", "input"]
    assert "input.inject" in agent["capabilities"]["unsupported"] and agent["metadata"]["protocol_version"] == "0.1.6"
    error(site.http.get("/agents/outro"), 404, "invalid_argument", "grafo desconhecido")
    # Rotas do protocolo fora do recorte dizem que não são suportadas.
    for method, path in (("GET", f"/threads/{paused}/history"), ("POST", f"/threads/{paused}/copy"),
                         ("POST", "/runs"), ("PUT", "/store/items"), ("DELETE", f"/threads/{paused}")):
        error(site.http.request(method, path), 501, "not_supported", "fora do recorte")
    from factory import stops

    stops.request(busy)
    site.wait(busy, "interrupted")


# --- comandos (7.2) -------------------------------------------------------------------------------------

def test_run_start_answers_before_provisioning_and_refuses_a_busy_thread(live):
    site = live({"propose": [("ok", proposes)]})
    site.deps.gate.clear()  # segura o provisionamento
    thread_id = site.new_thread()
    started = time.monotonic()
    response = site.command(thread_id, "run.start", {
        "assistant_id": "frente", "input": {"item": "---\ntitle: X\n---\n\ncorpo\n", "resumo_decisoes": "", "repositorio": "toy"}})
    assert response.status_code == 200 and time.monotonic() - started < 3
    body = response.json()
    assert body["type"] == "success" and body["id"] == 1 and body["result"]["run_id"]
    assert site.fake.provisioned == []  # a resposta chegou antes de a frente provisionar
    assert site.thread(thread_id)["status"] == "busy"

    busy = site.command(thread_id, "run.start", {"assistant_id": "frente", "input": {"item": "x", "repositorio": "toy"}})
    error(busy, 409, "invalid_argument", "execução em andamento")
    assert site.ctx.store.active_run(thread_id)["run_id"] == body["result"]["run_id"]  # a execução não foi afetada

    state = site.command(thread_id, "state.get", {"keys": ["item", "run_id"]}).json()["result"]
    assert state["status"] == "busy" and set(state["values"]) <= {"item", "run_id"}
    site.deps.gate.set()
    assert site.pending(thread_id)["kind"] == "aprovacao_specs" and len(site.fake.provisioned) == 1


def test_commands_on_an_interrupted_thread(live):
    site = live({"propose": [("ok", proposes)], "apply": [("ok", applies)], "revisao": [APPROVED]})
    t = site.start()
    pending = site.pending(t)
    iid = pending["interrupt_id"]

    refused = site.command(t, "run.start", {"assistant_id": "frente", "input": {"item": "x", "repositorio": "toy"}})
    error(refused, 409, "invalid_argument", "input.respond")
    state = site.command(t, "state.get").json()
    assert state["type"] == "success" and state["result"]["status"] == "interrupted"
    assert state["result"]["values"]["change"] == "add-done-command" and state["result"]["next"] == ["humano_specs"]
    assert [i["interrupt_id"] for i in state["result"]["interrupts"]] == [iid] and state["result"]["checkpoint"]["id"]

    # Fora do recorte: recusado, e o estado não muda.
    events_before = len(site.events(t))
    error(site.command(t, "input.inject", {"namespace": [], "message": {"role": "user", "content": "oi"}}),
          501, "not_supported", "input.inject")
    error(site.command(t, "state.fork", {"checkpoint_id": "x"}), 501, "not_supported")
    error(site.command(t, "frente.explodir"), 400, "unknown_command", "desconhecido")
    error(site.command(t, "input.respond", {"responses": []}), 501, "not_supported")
    error(site.command(t, "input.respond", {"interrupt_id": iid, "response": {"decisao": "aprovar"},
                                           "update": {"etapa": "apply"}}), 501, "not_supported", "update")
    error(site.command(t, "input.respond", {"interrupt_id": iid}), 400, "invalid_argument")
    error(site.respond(t, "0" * 32, {"decisao": "aprovar"}), 404, "no_such_interrupt", "desconhecida")
    assert site.pending(t)["interrupt_id"] == iid and len(site.events(t)) == events_before
    assert site.command(t, "state.get").json()["result"]["values"] == state["result"]["values"]

    # Resposta inválida para a frente: volta a ficar interrompida, com o motivo na nova interrupção.
    assert site.respond(t, iid, {"decisao": "talvez"}).status_code == 200
    again = site.pending(t)
    assert again["interrupt_id"] != iid and "decisao" in again["payload"]["resposta_recusada"]
    assert again["kind"] == "aprovacao_specs" and site.fake.keys() == [k for k in site.fake.keys() if ":propose:" in k]
    error(site.respond(t, iid, {"decisao": "aprovar"}), 404, "no_such_interrupt", "não está mais pendente")  # já respondida
    runs_before = len(site.ctx.store._all("SELECT 1 FROM runs WHERE thread_id = %s", (t,)))

    # A grafia do protocolo em camelCase também é aceita.
    ok = site.command(t, "input.respond", {"interruptId": again["interrupt_id"], "response": {"decisao": "aprovar"}})
    assert ok.status_code == 200
    ended = site.wait(t, "idle")
    assert ended["final_state"] == "pronta para integrar"
    assert len(site.ctx.store._all("SELECT 1 FROM runs WHERE thread_id = %s", (t,))) == runs_before + 1
    error(site.respond(t, again["interrupt_id"], {"decisao": "aprovar"}), 404, "no_such_interrupt")
    error(site.command(t, "run.start", {"assistant_id": "frente", "input": {"item": "x", "repositorio": "toy"}}),
          409, "invalid_argument", "já foi iniciada")


def test_command_attributed_to_the_token_identity_and_expired_token_has_no_effect(live):
    site = live({"propose": [("ok", proposes)]})
    t = site.start(headers=site.as_user("bruno"))
    pending = site.pending(t)
    assert site.ctx.store.last_run(t)["started_by"] == "bruno" and site.ctx.store.last_run(t)["started_by_sub"] == "id-bruno"
    expired = site.respond(t, pending["interrupt_id"], {"decisao": "rejeitar"}, headers=site.issuer.bearer("ana", exp_in=-5))
    assert expired.status_code == 401 and expired.json()["message"] == "token expirado"
    other = site.respond(t, pending["interrupt_id"], {"decisao": "rejeitar"},
                         headers=site.issuer.bearer("ana", iss="https://outro.exemplo/realms/x"))
    assert other.status_code == 401
    assert site.pending(t)["interrupt_id"] == pending["interrupt_id"]  # sem efeito: a pendência continua
    assert site.respond(t, pending["interrupt_id"], {"decisao": "rejeitar"}).status_code == 200
    ended = site.wait(t, "idle")
    assert ended["final_state"] == "abandonada" and ended["values"]["estado_final"] == "abandonada"
    assert ended["interrupts"] == [] and ended["ended_at"]


# --- fluxo de eventos (7.3) -----------------------------------------------------------------------------

def test_stream_filters_by_channel_and_replays_after_recreating_the_application(live):
    site = live({"propose": [("ok", proposes)]})
    t = site.start()
    site.pending(t)
    stored = site.events(t)
    assert {"custom", "tasks", "lifecycle", "input.requested"} <= {e["method"] for e in stored}

    def read(n, **kw):
        stream = site.stream(t, **kw)
        try:
            return [next(stream) for _ in range(n)]
        finally:
            stream.close()

    # Assinante só do canal de pedidos de decisão: recebe o pedido e nada de progresso.
    only_input = list(site.stream(t, channels=["input"], idle_s=1.5))
    assert [e["method"] for e in only_input] == ["input.requested"]
    only_progress = list(site.stream(t, channels=["custom"], idle_s=1.5))
    assert [e["method"] for e in only_progress] == ["custom"] * len([e for e in stored if e["method"] == "custom"])

    everything = read(len(stored))
    assert [e["seq"] for e in everything] == list(range(1, len(stored) + 1))
    assert everything == [{k: v for k, v in e.items() if k != "channel"} for e in stored]
    assert all(e["type"] == "event" and e["event_id"] == str(e["seq"]) for e in everything)

    error(site.http.post(f"/threads/{t}/stream", json={"channels": ["messages"]}), 501, "not_supported", "messages")
    error(site.http.post(f"/threads/{t}/stream", json={"channels": ["canal-x"]}), 400, "invalid_argument")
    error(site.http.post(f"/threads/{t}/stream", json={"since": -1}), 400, "invalid_argument")
    error(site.http.post("/threads/nao-existe/stream", json={}), 404, "invalid_argument")

    site.restart()  # aplicação recriada: os eventos vêm do banco
    assert read(len(stored)) == everything


def test_reconnect_since_a_sequence_gets_the_later_events_while_new_ones_arrive(live):
    site = live({})
    t = site.new_thread()
    for i in range(1, 41):
        site.ctx.executor.emit(t, "custom", {"i": i})
    received, done = [], threading.Event()

    def writer():
        for i in range(41, 121):
            site.ctx.executor.emit(t, "custom" if i % 3 else "lifecycle", {"i": i})
            time.sleep(0.002)
        done.set()

    def reader():
        for envelope in site.stream(t, since=40, timeout=10):
            received.append(envelope)
            if envelope["seq"] == 120:
                return

    reading = threading.Thread(target=reader)
    writing = threading.Thread(target=writer)
    writing.start()  # os novos chegam enquanto o cliente reabre o fluxo
    reading.start()
    reading.join(30)
    writing.join(30)
    assert done.is_set() and not reading.is_alive()
    assert [e["seq"] for e in received] == list(range(41, 121))  # de 41 em diante, sem repetição e sem lacuna
    assert [e["params"]["data"]["i"] for e in received] == list(range(41, 121))

    # Um assinante já conectado e em espera recebe o evento novo sem demora.
    arrivals = []

    def live_reader():
        for envelope in site.stream(t, since=120, timeout=10):
            arrivals.append((time.monotonic(), envelope))
            return

    waiting = threading.Thread(target=live_reader)
    waiting.start()
    time.sleep(0.5)
    sent_at = time.monotonic()
    site.ctx.executor.emit(t, "custom", {"i": 121})
    waiting.join(10)
    assert arrivals and arrivals[0][1]["seq"] == 121 and arrivals[0][0] - sent_at < 0.5


# --- repositórios cadastrados e limite (7.4) --------------------------------------------------------------

def test_registered_repository_free_path_and_unknown_name(live):
    site = live({"propose": [("ok", proposes)]})
    assert site.http.get("/api/repos").json() == {"repos": ["toy"]}
    t = site.start(repo="toy")
    paused = site.pending(t)
    thread = site.thread(t)
    assert thread["values"]["repo"] == str(site.repo) and thread["summary"]["repositorio"] == "toy"
    assert paused["kind"] == "aprovacao_specs"

    for bad, fragment in ((str(site.repo), "não um caminho"), ("../alvo", "não um caminho"), ("outro", "não cadastrado"),
                          ("", "nome de um repositório"), (None, "nome de um repositório")):
        thread_id = site.new_thread()
        refused = site.command(thread_id, "run.start", {"assistant_id": "frente", "input": {
            "item": "---\ntitle: X\n---\n\ncorpo\n", "resumo_decisoes": "", "repositorio": bad}})
        error(refused, 400, "invalid_argument", fragment)
        after = site.thread(thread_id)
        assert after["status"] == "idle" and after["agent_id"] is None and after["values"] == {}
    assert len(site.fake.provisioned) == 1 and len(site.fake.sessions) == 1  # nenhum sandbox nem sessão a mais

    thread_id = site.new_thread()
    error(site.command(thread_id, "run.start", {"assistant_id": "frente", "input": {"repositorio": "toy"}}),
          400, "invalid_argument", "`item`")
    error(site.command(thread_id, "run.start", {"assistant_id": "frente", "input": {"item": "x", "repositorio": "toy",
                                                                                     "extra": 1}}), 400, "invalid_argument", "extra")
    error(site.command(thread_id, "run.start", {"assistant_id": "outro", "input": {}}), 400, "invalid_argument", "grafo desconhecido")
    error(site.command(thread_id, "run.start", {"assistant_id": "frente", "input": {"item": "x", "repositorio": "toy"},
                                                "config": {"configurable": {"operador": "root"}}}), 501, "not_supported", "config")
    error(site.command(thread_id, "run.start", {}), 400, "invalid_argument", "`input` é obrigatório")
    # Cadastrar um repositório não exige reinício.
    site.repos_file.write_text(site.repos_file.read_text() + f'segundo = "{site.repo}"\n')
    assert site.http.get("/api/repos").json() == {"repos": ["segundo", "toy"]}


def test_active_front_limit_refuses_a_start_but_never_an_answer(live):
    site = live({"propose": [("ok", proposes), ("ok", proposes), ("ok", proposes)]}, max_active_fronts=2)
    a, b = site.start(), site.start()
    pa, _ = site.pending(a), site.pending(b)
    assert site.http.get("/api/limits").json() == {"active": 2, "limit": 2}
    third = site.new_thread()
    refused = site.command(third, "run.start", {"assistant_id": "frente", "input": {
        "item": "---\ntitle: X\n---\n\ncorpo\n", "resumo_decisoes": "", "repositorio": "toy"}})
    body = error(refused, 409, "invalid_argument", "2 de 2 frentes ativas")
    assert (body["active"], body["limit"]) == (2, 2)
    assert site.thread(third)["status"] == "idle" and len(site.fake.provisioned) == 2

    assert site.respond(a, pa["interrupt_id"], {"decisao": "rejeitar"}).status_code == 200  # resposta aceita no limite
    assert site.wait(a, "idle")["final_state"] == "abandonada"
    assert site.http.get("/api/limits").json() == {"active": 1, "limit": 2}
    site.start(third)  # a frente encerrada liberou a vaga
    site.pending(third)


# --- pendências, identidade, grafo e relatório (7.5) ------------------------------------------------------

def test_pending_me_graph_and_report(live):
    site = live({"propose": [("ok", proposes), ("ok", proposes), ("wait_stop", 20)], "apply": [("ok", applies)],
                 "revisao": [APPROVED]}, max_active_fronts=5)
    a = site.start()
    pa = site.pending(a)  # espera a primeira pausar: a lista vem da pendência mais antiga para a mais nova
    b = site.start()
    pb = site.pending(b)
    running = site.start()
    assert site.fake.waiting.wait(30)

    pending = site.http.get("/api/pending").json()
    assert [(p["thread_id"], p["interrupt_id"], p["kind"]) for p in pending] == [
        (a, pa["interrupt_id"], "aprovacao_specs"), (b, pb["interrupt_id"], "aprovacao_specs")]
    assert all(p["created_at"] and p["summary"]["titulo"] == "Marcar tarefa como concluída" for p in pending)
    assert all(p["payload"] is None for p in pending)  # a lista é leve; o conteúdo vem com a thread

    assert site.http.get("/api/me").json() == {"sub": "id-ana", "username": "ana", "roles": ["factory-operator"]}
    assert site.http.get("/api/me", headers=site.as_user("bruno")).json()["username"] == "bruno"

    graph = site.http.get("/api/agents/frente/graph").json()
    nodes = {n["id"]: n["kind"] for n in graph["nodes"]}
    from factory.graph.build import build_graph

    expected = build_graph().get_graph()
    assert set(nodes) == set(expected.nodes) and len(graph["edges"]) == len(expected.edges)
    assert nodes["dev_acompanhar"] == "step" and nodes["humano_specs"] == "human" and nodes["__start__"] == "start"
    assert {"source": "__start__", "target": "validar_entrada", "conditional": False} in graph["edges"]
    assert {"source": "humano_specs", "target": "dev_preparar", "conditional": True} in graph["edges"]
    error(site.http.get("/api/agents/outro/graph"), 404, "invalid_argument")

    not_yet = site.http.get(f"/api/threads/{running}/report")
    error(not_yet, 404, "invalid_argument", "ainda não existe")
    error(site.http.get(f"/api/threads/{a}/report"), 404, "invalid_argument", "ainda não existe")  # em pausa
    # A rota não aceita caminho: qualquer coisa além do identificador cai fora das rotas.
    assert site.http.get(f"/api/threads/{a}/report/../../etc/passwd").status_code in (404, 501)
    assert site.http.get(f"/api/threads/{a}/report", params={"path": "/etc/passwd"}).status_code == 404

    site.respond(a, pa["interrupt_id"], {"decisao": "aprovar"}, headers=site.as_user("bruno"))
    ended = site.wait(a, "idle")
    report = site.http.get(f"/api/threads/{a}/report")
    assert report.status_code == 200 and report.headers["content-type"].startswith("text/markdown")
    assert "pronta para integrar" in report.text and ended["values"]["branch"] in report.text
    assert "por **bruno**" in report.text and "aprovacao_specs" in report.text
    assert [p["thread_id"] for p in site.http.get("/api/pending").json()] == [b]  # a respondida saiu da lista
    from factory import stops

    stops.request(running)
    site.wait(running, "interrupted")


# --- painel não construído, política de conteúdo e cabeçalho do painel (8.1, 5.3) ---------------------------

def test_without_the_panel_the_root_explains_and_the_api_works(live):
    site = live({"propose": [("ok", proposes)]})
    root = site.http.get("/", headers={"Accept": "text/html"})
    assert root.status_code == 200 and "npm run build" in root.text and "factory/panel" in root.text
    csp = root.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "http" not in csp and "*" not in csp and "unsafe" not in csp
    assert root.headers["x-content-type-options"] == "nosniff" and root.headers["x-frame-options"] == "DENY"
    assert site.http.get("/sem-painel.css").headers["content-type"].startswith("text/css")
    assert site.http.get("/assets/app.js").status_code == 404
    assert site.pending(site.start())["kind"] == "aprovacao_specs"  # um comando pela API é atendido normalmente

    # Com o painel construído, a raiz entrega o index.html com a mesma política.
    dist = site.ctx.settings.panel_dist
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<!doctype html><title>Painel</title><script type="module" src="/assets/app.js"></script>')
    (dist / "assets" / "app.js").write_text("console.log('painel')")
    built = site.http.get("/")
    assert built.status_code == 200 and "<title>Painel</title>" in built.text
    assert built.headers["content-security-policy"] == csp and built.headers["cache-control"] == "no-cache"
    assert site.http.get("/assets/app.js").text == "console.log('painel')"
    assert site.http.get("/assets/../../repos.toml").status_code in (400, 404)
    anonymous = site.http.get("/assets/app.js", headers={"Authorization": ""})
    assert anonymous.status_code == 401  # os arquivos do painel também exigem identidade


def test_cookie_session_from_another_site_cannot_send_a_command(live):
    from factory.server.auth import PANEL_HEADER, SESSION_COOKIE
    from factory.server.store import Identity

    site = live({"propose": [("ok", proposes)]})
    t = site.start()
    pending = site.pending(t)
    session_id = site.ctx.store.create_session(Identity("id-ana", "ana", ("factory-operator",)), 3600)
    cookie = {"Authorization": "", "Cookie": f"{SESSION_COOKIE}={session_id}"}
    body = {"id": 1, "method": "input.respond", "params": {"interrupt_id": pending["interrupt_id"], "response": {"decisao": "aprovar"}}}
    forged = site.http.post(f"/threads/{t}/commands", json=body, headers=cookie)
    assert forged.status_code == 403 and PANEL_HEADER in forged.json()["message"]
    assert site.pending(t)["interrupt_id"] == pending["interrupt_id"] and site.fake.keys() == [site.fake.keys()[0]]
    assert site.http.get(f"/threads/{t}", headers=cookie).status_code == 200  # leitura com cookie não precisa do cabeçalho
    # A sessão vence com o formulário aberto: a resposta é recusada, nada muda, e depois de um novo login ela entra.
    with site.ctx.store.pool.connection() as conn:
        assert conn.execute("UPDATE sessions SET expires_at = now() - interval '1 second'").rowcount == 1
    expired = site.http.post(f"/threads/{t}/commands", json=body, headers={**cookie, PANEL_HEADER: "1"})
    assert expired.status_code == 401 and expired.json()["error"] == "unauthenticated"
    assert site.pending(t)["interrupt_id"] == pending["interrupt_id"] and site.thread(t)["status"] == "interrupted"
    assert site.ctx.store.active_run(t) is None
    session_id = site.ctx.store.create_session(Identity("id-ana", "ana", ("factory-operator",)), 3600)
    cookie = {"Authorization": "", "Cookie": f"{SESSION_COOKIE}={session_id}", PANEL_HEADER: "1"}
    assert site.http.post(f"/threads/{t}/commands", json={**body, "params": {**body["params"], "response": {"decisao": "rejeitar"}}},
                          headers=cookie).status_code == 200
    ended = site.wait(t, "idle")
    assert [h["autor"] for h in ended["values"]["historico"] if h["tipo"] == "decisao"] == ["ana"]


def test_open_stream_ends_when_the_session_ends(live):
    import httpx

    from factory.server.auth import PANEL_HEADER, SESSION_COOKIE
    from factory.server.store import Identity

    site = live({})
    t = site.new_thread()
    site.ctx.executor.emit(t, "custom", {"i": 1})
    session_id = site.ctx.store.create_session(Identity("id-ana", "ana", ("factory-operator",)), 3600)
    headers = {"Cookie": f"{SESSION_COOKIE}={session_id}", PANEL_HEADER: "1"}
    lines, started = [], time.monotonic()
    with httpx.Client(base_url=site.url, timeout=10) as browser:
        with browser.stream("POST", f"/threads/{t}/stream", json={}, headers=headers) as response:
            assert response.status_code == 200
            for line in response.iter_lines():
                lines.append(line)
                if line.startswith("data: ") and len(lines) < 10:
                    site.ctx.store.delete_session(session_id)  # a pessoa saiu com o fluxo aberto
    assert time.monotonic() - started < 5  # o servidor fechou o fluxo sozinho, no intervalo seguinte
    assert "event: closed" in lines and any("unauthenticated" in line for line in lines)
    site.ctx.executor.emit(t, "custom", {"i": 2})
    assert not any('"i": 2' in line for line in lines)
