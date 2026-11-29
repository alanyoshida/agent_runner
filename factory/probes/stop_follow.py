"""Tarefa 1.4 (change add-run-server-and-panel): parada cooperativa do acompanhamento (design D7).

Protótipo: o laço de espera do `SessionDriver.follow` chama `self.clock()` a cada volta (no máximo a
cada `poll_s`). Aqui o relógio consulta um `should_stop` e levanta uma exceção, que o protótipo converte
em abort da sessão e num resultado "interrompida". Mede o tempo entre o pedido de parada e o retorno,
com a sessão ocupada e sem nenhum evento chegando — o pior caso para um acompanhamento longo.

A implementação de verdade (tarefa 3.3) põe a consulta no próprio laço, ao lado do tempo esgotado.

    uv run --project factory python factory/probes/stop_follow.py
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from fakes import SID, FakeAPI  # noqa: E402
from factory.session import CheckResult, SessionDriver, StepCounters  # noqa: E402


class _StopRequested(Exception):
    pass


class StoppableDriver(SessionDriver):
    def follow_stoppable(self, step, session_id, *, should_stop, counters, **kw):
        real_clock = self.clock

        def clock() -> float:
            if should_stop():
                raise _StopRequested
            return real_clock()

        self.clock = clock
        try:
            return ("resultado", self.follow(step, session_id, counters=counters, **kw))
        except _StopRequested:
            self.api.abort(session_id)
            return ("interrompida", counters)
        finally:
            self.clock = real_clock


def medir(poll_s: float, wait_before_stop_s: float) -> tuple[float, str, list[str], float]:
    api = FakeAPI()  # sem roteiro: depois do envio a sessão fica ocupada e não chega nenhum evento
    with tempfile.TemporaryDirectory(prefix="probe-stop-") as tmp:
        drv = StoppableDriver(api, Path(tmp) / "events.jsonl", poll_s=poll_s)
        drv.send(SID, "probe:apply:1", "APPLY")
        stop = threading.Event()
        counters = StepCounters()
        box: dict = {}

        def run() -> None:
            box["out"] = drv.follow_stoppable("apply", SID, should_stop=stop.is_set, counters=counters,
                                              check=lambda: CheckResult(True, "ok"), timeout_active_s=1800,
                                              expect_send_key="probe:apply:1")
            box["t_end"] = time.monotonic()

        t = threading.Thread(target=run)
        t.start()
        time.sleep(wait_before_stop_s)
        assert t.is_alive(), "o acompanhamento terminou antes do pedido de parada"
        t_stop = time.monotonic()
        stop.set()
        t.join(10)
        assert not t.is_alive(), "o acompanhamento não parou em 10 s"
        return box["t_end"] - t_stop, box["out"][0], api.aborted, counters.active_s


def main() -> int:
    ok = True
    for poll_s in (0.5, 0.1):
        delays = []
        for i in range(5):
            # Esperas desalinhadas do intervalo do laço: com 2,0 s cravados o pedido cairia sempre
            # junto de uma volta e o atraso mediria zero.
            delay, kind, aborted, active = medir(poll_s, 2.0 + 0.13 * (i + 1))
            delays.append(delay)
            ok &= kind == "interrompida" and aborted == [SID] and delay < 5 and active >= 1.5
        print(f"poll_s={poll_s}: atraso entre o pedido e o retorno (5 medidas) = "
              f"{', '.join(f'{d:.3f}s' for d in delays)} | resultado={kind} | abort={aborted} | tempo ativo preservado={active:.1f}s")
    print("RESULTADO:", "ok" if ok else "FALHOU")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
