"""Persistência do servidor de execuções em Postgres (spec run-server; tarefas 4.1 a 4.4)."""

import threading

import pytest

from factory.server import db
from factory.server.store import Conflict, Identity, LimitReached, NotFound, StoreError

pytestmark = pytest.mark.postgres

TABLES = {"threads", "runs", "events", "interrupts", "sessions", "schema_migrations"}


def tables(conn):
    return {r["tablename"] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()}


# --- esquema (4.1) ------------------------------------------------------------------------------

def test_empty_database_gets_current_schema_and_rerun_changes_nothing(database_url):
    with db.connect(database_url) as conn:
        assert db.apply_schema(conn) == [name for _, name, _ in db.migrations()]
        assert TABLES <= tables(conn)
        assert db.schema_version(conn) == len(db.migrations())
        before = conn.execute("SELECT version, name, applied_at FROM schema_migrations ORDER BY version").fetchall()
        assert db.apply_schema(conn) == []
        assert conn.execute("SELECT version, name, applied_at FROM schema_migrations ORDER BY version").fetchall() == before


def test_failed_migration_leaves_nothing_behind(database_url, tmp_path):
    (tmp_path / "001_boa.sql").write_text("CREATE TABLE a (x int);")
    (tmp_path / "002_ruim.sql").write_text("CREATE TABLE b (x int); SELECT erro_de_proposito();")
    with db.connect(database_url) as conn:
        with pytest.raises(Exception, match="erro_de_proposito"):
            db.apply_schema(conn, tmp_path)
        assert tables(conn) == set()  # a transação inteira foi desfeita


def test_migration_numbering_must_be_contiguous(tmp_path):
    (tmp_path / "001_a.sql").write_text("SELECT 1;")
    (tmp_path / "003_c.sql").write_text("SELECT 1;")
    with pytest.raises(db.DatabaseError, match="lacuna"):
        db.migrations(tmp_path)


# --- threads, execuções e interrupções (4.2) -------------------------------------------------------

def test_thread_create_read_and_search_by_status(store, ana):
    a = store.create_thread(ana, agent_id="frente", metadata={"nota": "x"})
    b = store.create_thread(ana, agent_id="frente")
    assert store.get_thread(a["thread_id"])["metadata"] == {"nota": "x"}
    assert a["status"] == "idle" and a["created_by"] == "ana" and a["created_by_sub"] == "id-ana"
    store.start_run(b["thread_id"], ana, kind="start", payload={"item": "i"})
    assert [t["thread_id"] for t in store.search_threads(status="busy")] == [b["thread_id"]]
    assert [t["thread_id"] for t in store.search_threads(status="idle")] == [a["thread_id"]]
    assert len(store.search_threads()) == 2
    with pytest.raises(NotFound):
        store.get_thread("nao-existe")
    with pytest.raises(StoreError, match="situação desconhecida"):
        store.search_threads(status="rodando")
    with pytest.raises(Conflict):
        store.create_thread(ana, agent_id="frente", thread_id=a["thread_id"])


def test_run_start_finish_and_one_active_per_thread(store, ana, bruno):
    t = store.create_thread(ana, agent_id="frente")["thread_id"]
    run = store.start_run(t, bruno, kind="start", payload={"item": "i"})
    assert run["status"] == "running" and run["started_by"] == "bruno" and run["payload"] == {"item": "i"}
    assert store.get_thread(t)["status"] == "busy" and store.active_run(t)["run_id"] == run["run_id"]
    assert [r["run_id"] for r in store.running_runs()] == [run["run_id"]]
    with pytest.raises(Conflict, match="em andamento"):
        store.start_run(t, ana, kind="start", payload={})
    done = store.finish_run(run["run_id"], status="completed", final_state="abandonada", summary={"etapa": "propose"})
    assert done["status"] == "completed" and done["finished_at"] is not None
    thread = store.get_thread(t)
    assert (thread["status"], thread["final_state"], thread["summary"]) == ("idle", "abandonada", {"etapa": "propose"})
    assert thread["ended_at"] is not None and store.active_run(t) is None and store.running_runs() == []
    with pytest.raises(Conflict, match="já foi iniciada"):
        store.start_run(t, ana, kind="start", payload={})
    with pytest.raises(Conflict, match="não está em andamento"):
        store.finish_run(run["run_id"], status="completed")


def test_error_run_can_only_be_retried(store, ana):
    t = store.create_thread(ana, agent_id="frente")["thread_id"]
    run = store.start_run(t, ana, kind="start", payload={})
    store.finish_run(run["run_id"], status="error", error="RuntimeError: caiu")
    thread = store.get_thread(t)
    assert thread["status"] == "error" and thread["error"] == "RuntimeError: caiu"
    assert store.get_run(run["run_id"])["error"] == "RuntimeError: caiu"
    with pytest.raises(Conflict, match="sem input"):
        store.start_run(t, ana, kind="start", payload={})
    retry = store.start_run(t, ana, kind="retry", payload={})
    assert retry["kind"] == "retry" and store.get_thread(t)["status"] == "busy" and store.get_thread(t)["error"] is None


def test_interrupt_pending_answer_once_with_author(store, ana, bruno):
    t = store.create_thread(ana, agent_id="frente")["thread_id"]
    run = store.start_run(t, ana, kind="start", payload={})
    store.finish_run(run["run_id"], status="interrupted",
                     interrupts=[{"interrupt_id": "i1", "payload": {"tipo": "aprovacao_specs", "contexto": {}}}])
    assert store.get_thread(t)["status"] == "interrupted"
    (pending,) = store.pending_interrupts(t)
    assert (pending["interrupt_id"], pending["kind"], pending["status"]) == ("i1", "aprovacao_specs", "pending")
    with pytest.raises(Conflict, match="input.respond"):
        store.start_run(t, ana, kind="start", payload={})

    with pytest.raises(StoreError, match="desconhecida") as unknown:
        store.respond(t, "nao-existe", {"decisao": "aprovar"}, bruno)
    assert unknown.value.code == "no_such_interrupt"
    run2 = store.respond(t, "i1", {"decisao": "aprovar"}, bruno)
    assert run2["kind"] == "respond" and run2["payload"] == {"interrupt_id": "i1", "response": {"decisao": "aprovar"}}
    row = store.get_interrupt(t, "i1")
    assert (row["status"], row["answered_by"], row["answered_by_sub"]) == ("answered", "bruno", "id-bruno")
    assert row["answered_at"] is not None and row["response"] == {"decisao": "aprovar"}
    assert store.pending_interrupts() == [] and store.get_thread(t)["status"] == "busy"

    with pytest.raises(StoreError, match="respondida por bruno") as twice:
        store.respond(t, "i1", {"decisao": "rejeitar"}, ana)
    assert twice.value.code == "no_such_interrupt"
    assert store.get_interrupt(t, "i1")["response"] == {"decisao": "aprovar"}
    assert len(store.running_runs()) == 1  # a segunda resposta não abriu execução


def test_new_interrupt_replaces_the_old_pending_ones(store, ana):
    t = store.create_thread(ana, agent_id="frente")["thread_id"]
    run = store.start_run(t, ana, kind="start", payload={})
    store.finish_run(run["run_id"], status="interrupted", interrupts=[{"interrupt_id": "i1", "payload": {"tipo": "a"}}])
    run = store.respond(t, "i1", {"decisao": "talvez"}, ana)
    store.finish_run(run["run_id"], status="interrupted",
                     interrupts=[{"interrupt_id": "i2", "payload": {"tipo": "a", "resposta_recusada": "motivo"}}])
    assert [(p["interrupt_id"], p["payload"]["resposta_recusada"]) for p in store.pending_interrupts(t)] == [("i2", "motivo")]
    assert store.get_interrupt(t, "i1")["status"] == "answered"


def test_concurrent_answers_only_one_wins(store, ana, bruno):
    t = store.create_thread(ana, agent_id="frente")["thread_id"]
    run = store.start_run(t, ana, kind="start", payload={})
    store.finish_run(run["run_id"], status="interrupted", interrupts=[{"interrupt_id": "i1", "payload": {"tipo": "a"}}])
    results, barrier = [], threading.Barrier(2)

    def answer(who):
        barrier.wait()
        try:
            store.respond(t, "i1", {"decisao": who.username}, who)
            results.append("ok")
        except StoreError as exc:
            results.append(exc.code)

    workers = [threading.Thread(target=answer, args=(w,)) for w in (ana, bruno)]
    [w.start() for w in workers]
    [w.join() for w in workers]
    assert sorted(results) == ["no_such_interrupt", "ok"] and len(store.running_runs()) == 1


def test_active_front_limit_counts_fronts_without_final_state(store, ana):
    ids = [store.create_thread(ana, agent_id="frente")["thread_id"] for _ in range(4)]
    r0 = store.start_run(ids[0], ana, kind="start", payload={}, max_active=2)
    r1 = store.start_run(ids[1], ana, kind="start", payload={}, max_active=2)
    store.finish_run(r1["run_id"], status="interrupted", interrupts=[{"interrupt_id": "i", "payload": {"tipo": "a"}}])
    assert store.count_active_fronts() == 2  # uma em andamento e uma em pausa; as não iniciadas não contam
    with pytest.raises(LimitReached, match="2 de 2 frentes ativas") as limit:
        store.start_run(ids[2], ana, kind="start", payload={}, max_active=2)
    assert (limit.value.active, limit.value.limit) == (2, 2)
    assert store.get_thread(ids[2])["status"] == "idle" and not store.get_thread(ids[2])["started"]
    store.respond(ids[1], "i", {"decisao": "x"}, ana)  # responder nunca é recusado pelo limite
    store.finish_run(r0["run_id"], status="completed", final_state="falha")
    store.start_run(ids[2], ana, kind="start", payload={}, max_active=2)  # a encerrada liberou a vaga


# --- eventos (4.3) --------------------------------------------------------------------------------

def test_event_sequence_has_no_gaps_under_concurrent_writers(store, ana):
    t = store.create_thread(ana, agent_id="frente")["thread_id"]
    other = store.create_thread(ana, agent_id="frente")["thread_id"]

    def write(tag):
        for i in range(60):
            store.append_event(t, "custom", {"namespace": [], "timestamp": 0, "data": {"tag": tag, "i": i}})
            store.append_event(other, "custom", {"namespace": [], "timestamp": 0, "data": {"tag": tag}})

    workers = [threading.Thread(target=write, args=(tag,)) for tag in ("a", "b")]
    [w.start() for w in workers]
    [w.join() for w in workers]
    events = store.events_since(t, 0, limit=1000)
    assert [e["seq"] for e in events] == list(range(1, 121))
    for tag in ("a", "b"):  # cada escritor vê os próprios eventos na ordem em que escreveu
        assert [e["params"]["data"]["i"] for e in events if e["params"]["data"]["tag"] == tag] == list(range(60))
    assert [e["seq"] for e in store.events_since(other, 0, limit=1000)] == list(range(1, 121))


def test_events_since_returns_only_later_ones_in_the_envelope(store, ana):
    t = store.create_thread(ana, agent_id="frente")["thread_id"]
    for i in range(1, 46):
        method = "input.requested" if i == 43 else "custom"
        got = store.append_event(t, method, {"namespace": [], "timestamp": 1, "data": {"i": i}}, run_id="r")
        assert got == {"type": "event", "event_id": str(i), "seq": i, "method": method,
                       "params": {"namespace": [], "timestamp": 1, "data": {"i": i}}}
    later = store.events_since(t, 40)
    assert [e["seq"] for e in later] == [41, 42, 43, 44, 45]
    assert later[2]["method"] == "input.requested" and later[2]["channel"] == "input" and later[0]["channel"] == "custom"
    assert store.events_since(t, 45) == []
    with pytest.raises(NotFound):
        store.append_event("nao-existe", "custom", {})


def test_events_of_fronts_ended_before_retention_are_removed(store, ana, pool):
    old, recent, paused = (store.create_thread(ana, agent_id="frente")["thread_id"] for _ in range(3))
    for t in (old, recent):
        run = store.start_run(t, ana, kind="start", payload={})
        store.append_event(t, "lifecycle", {"data": {"event": "running"}})
        store.finish_run(run["run_id"], status="completed", final_state="falha")
    run = store.start_run(paused, ana, kind="start", payload={})
    store.append_event(paused, "lifecycle", {"data": {"event": "running"}})
    store.finish_run(run["run_id"], status="interrupted", interrupts=[{"interrupt_id": "i", "payload": {}}])
    with pool.connection() as conn:
        conn.execute("UPDATE threads SET ended_at = now() - interval '31 days', created_at = now() - interval '90 days' "
                     "WHERE thread_id = %s", (old,))
        conn.execute("UPDATE threads SET created_at = now() - interval '90 days' WHERE thread_id = %s", (paused,))
    assert store.purge_events(30) == 1
    assert store.events_since(old) == []
    assert len(store.events_since(recent)) == 1 and len(store.events_since(paused)) == 1
    assert store.get_thread(old)["final_state"] == "falha"  # o estado da thread não depende dos eventos


# --- sessões (usadas pela autenticação) ------------------------------------------------------------

def test_session_lifecycle(store, ana, pool):
    sid = store.create_session(ana, ttl_s=3600)
    assert store.get_session(sid) == Identity("id-ana", "ana", ("factory-operator",))
    assert store.get_session("outro") is None
    with pool.connection() as conn:
        stored = conn.execute("SELECT session_hash FROM sessions").fetchone()["session_hash"]
        assert sid not in stored and len(stored) == 64  # o banco guarda só o hash
        conn.execute("UPDATE sessions SET expires_at = now() - interval '1 second'")
    assert store.get_session(sid) is None and store.purge_sessions() == 1
    sid = store.create_session(ana, ttl_s=3600)
    assert store.delete_session(sid) is True and store.get_session(sid) is None and store.delete_session(sid) is False


# --- trava de instância e checkpointer (4.4) -------------------------------------------------------

def test_second_instance_is_refused_until_the_first_releases(database_url):
    first = db.InstanceLock(database_url)
    with pytest.raises(db.InstanceActive, match="instância ativa"):
        db.InstanceLock(database_url)
    first.release()
    db.InstanceLock(database_url).release()


def test_compiled_graph_writes_checkpoints_to_the_database(pool, tmp_path):
    import shutil

    if shutil.which("openspec") is None:
        pytest.skip("CLI openspec não instalado")
    from factory.graph.build import build_graph
    from graph_support import FakeDeps, FakeServer, make_target, proposes

    saver = db.make_checkpointer(pool)
    graph = build_graph(FakeDeps(FakeServer(script={"propose": [("ok", proposes)]}), tmp_path / "runs"), checkpointer=saver)
    config = {"configurable": {"thread_id": "t-pg"}}
    item = "---\nid: item-1\ntitle: Marcar tarefa\n---\n\nAdicionar `done`.\n"
    out = graph.invoke({"item": item, "resumo_decisoes": "", "repositorio": str(make_target(tmp_path))}, config,
                       durability="sync")
    assert out["__interrupt__"][0].value["tipo"] == "aprovacao_specs"
    with pool.connection() as conn:
        n = conn.execute("SELECT count(*) AS n FROM checkpoints WHERE thread_id = 't-pg'").fetchone()["n"]
    assert n >= 8  # um por passo do grafo até a pausa
    # Um grafo novo sobre o mesmo banco vê a mesma interrupção pendente.
    again = build_graph(FakeDeps(FakeServer(), tmp_path / "runs"), checkpointer=db.make_checkpointer(pool))
    state = again.get_state(config)
    assert state.next == ("humano_specs",) and state.tasks[0].interrupts[0].id == out["__interrupt__"][0].id
