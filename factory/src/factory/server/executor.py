"""Executor das execuções (design D4, D6 e D7).

Cada execução roda o grafo de forma síncrona numa thread própria. Cada evento é gravado em Postgres antes
de os assinantes serem avisados (`Broker`), de modo que quem relê do banco nunca perde um evento.

As threads são `daemon`: ao parar o servidor, uma execução em andamento fica marcada como tal no banco e é
retomada do último checkpoint na subida seguinte (`resume_pending`), sem reenviar comando ao agente.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from langgraph.types import Command

from factory import stops
from factory.server.agents import Agent
from factory.server.events import RunStream, event
from factory.server.store import Store

log = logging.getLogger("factory.server.executor")
RUN_TIMEOUT_S = 24 * 3600


class Broker:
    """Avisa os assinantes de uma thread de que há evento novo no banco.

    O aviso não carrega o evento: quem acorda relê do banco a partir do último `seq` que entregou. Assim a
    passagem da releitura para a entrega ao vivo não tem lacuna nem repetição.
    """

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._waiters: dict[str, set[asyncio.Event]] = {}

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def listen(self, thread_id: str) -> asyncio.Event:
        """Registra um aviso (no laço do servidor). Registre antes de reler o banco."""
        waiter = asyncio.Event()
        self._waiters.setdefault(thread_id, set()).add(waiter)
        return waiter

    def unlisten(self, thread_id: str, waiter: asyncio.Event) -> None:
        waiters = self._waiters.get(thread_id)
        if waiters:
            waiters.discard(waiter)
            if not waiters:
                self._waiters.pop(thread_id, None)

    def _wake(self, thread_id: str) -> None:
        for waiter in self._waiters.get(thread_id, ()):
            waiter.set()

    def publish(self, thread_id: str) -> None:
        """Chamado de qualquer thread, depois de o evento estar gravado."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._wake, thread_id)
            except RuntimeError:  # laço encerrando
                pass


class Executor:
    def __init__(self, agents: dict[str, Agent], store: Store, broker: Broker | None = None, *,
                 run_timeout_s: float = RUN_TIMEOUT_S) -> None:
        self.agents = agents
        self.store = store
        self.broker = broker or Broker()
        self.run_timeout_s = run_timeout_s
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    # --- eventos --------------------------------------------------------------------------------
    def emit(self, thread_id: str, method: str, data: dict[str, Any], *, run_id: str | None = None) -> dict[str, Any]:
        return self._emit(thread_id, event(method, data), run_id)

    def _emit(self, thread_id: str, ev: dict[str, Any], run_id: str | None) -> dict[str, Any]:
        stored = self.store.append_event(thread_id, ev["method"], ev["params"], run_id=run_id)
        self.broker.publish(thread_id)
        return stored

    # --- execução -------------------------------------------------------------------------------
    def submit(self, run: dict[str, Any], agent_id: str) -> None:
        """Roda em segundo plano uma execução já registrada em `runs` como em andamento."""
        thread_id = run["thread_id"]
        for_thread = getattr(self.agents, "for_thread", None)
        agent = for_thread(thread_id, agent_id) if for_thread else self.agents[agent_id]
        worker = threading.Thread(target=self._work, args=(run, agent),
                                  name=f"run-{thread_id[:8]}", daemon=True)
        with self._lock:
            self._threads[run["run_id"]] = worker
        worker.start()

    def active(self) -> int:
        with self._lock:
            return sum(1 for t in self._threads.values() if t.is_alive())

    def join(self, run_id: str, timeout: float | None = None) -> bool:
        """Espera a thread de uma execução terminar (para testes e sondas). Devolve False se ainda roda."""
        with self._lock:
            worker = self._threads.get(run_id)
        if worker is None:
            return True
        worker.join(timeout)
        return not worker.is_alive()

    def _graph_input(self, agent: Agent, run: dict[str, Any], config: dict[str, Any]) -> Any:
        """Entrada do grafo para esta execução, olhando o que o checkpoint já tem.

        Serve para a primeira chamada e para a retomada depois de um reinício: a entrada ou a resposta só é
        entregue de novo se o grafo ainda não a absorveu; senão, o grafo continua do último checkpoint.
        """
        state = agent.graph.get_state(config)
        payload = run["payload"] or {}
        if run["kind"] == "respond":
            pending = {i.id for task in state.tasks for i in task.interrupts}
            if payload.get("interrupt_id") in pending:
                return Command(resume={payload["interrupt_id"]: payload.get("response")})
            return None
        if run["kind"] == "start" and state.created_at is None:
            return payload.get("input")
        return None

    def _work(self, run: dict[str, Any], agent: Agent) -> None:
        thread_id, run_id = run["thread_id"], run["run_id"]
        config = {"configurable": {"thread_id": thread_id,
                                   "operador": {"usuario": run["started_by"], "sub": run["started_by_sub"]}}}
        stops.clear(thread_id)  # um pedido de parada antigo não vale para esta execução
        final = None
        try:
            stream = RunStream(agent.graph, self._graph_input(agent, run, config), config, run_id=run_id,
                               on_values=lambda values: self.store.update_summary(thread_id, agent.summarize(values)),
                               timeout_s=self.run_timeout_s)
            for ev in stream:
                if stream.result is not None:
                    final = ev  # o lifecycle final só sai depois de a execução estar fechada no banco
                    break
                self._emit(thread_id, ev, run_id)
            result = stream.result
            assert result is not None and final is not None
            summary = agent.summarize(result.values)
            if result.status == "failed":
                log.error("execução %s da thread %s falhou: %s", run_id, thread_id, result.error)
                self.store.finish_run(run_id, status="error", error=result.error, summary=summary)
            elif result.status == "interrupted":
                self.store.finish_run(run_id, status="interrupted", interrupts=result.interrupts, summary=summary)
                for item in result.interrupts:
                    self._emit(thread_id, event("input.requested", item), run_id)
            else:
                self.store.finish_run(run_id, status="completed", summary=summary,
                                      final_state=agent.final_state(result.values))
            self._emit(thread_id, final, run_id)
        except Exception:
            # Falha do próprio servidor (banco fora, por exemplo): a execução fica marcada como em andamento
            # e é retomada na próxima subida.
            log.exception("execução %s da thread %s parou por erro do servidor", run_id, thread_id)
        finally:
            stops.clear(thread_id)
            with self._lock:
                self._threads.pop(run_id, None)

    # --- retomada na subida ---------------------------------------------------------------------
    def resume_pending(self) -> list[str]:
        """Retoma do último checkpoint as execuções que estavam em andamento quando o servidor parou."""
        resumed = []
        for run in self.store.running_runs():
            thread = self.store.get_thread(run["thread_id"])
            agent_id = thread["agent_id"]
            if agent_id not in self.agents:
                log.error("execução %s: o grafo %r não é mais servido; fica marcada como erro", run["run_id"], agent_id)
                self.store.finish_run(run["run_id"], status="error", error=f"grafo {agent_id!r} não é mais servido")
                continue
            log.info("retomando a execução %s da thread %s (iniciada por %s)", run["run_id"], run["thread_id"],
                     run["started_by"])
            self.submit(run, agent_id)
            resumed.append(run["run_id"])
        return resumed

    # --- parada ---------------------------------------------------------------------------------
    def request_stop(self, thread_id: str) -> None:
        stops.request(thread_id)
