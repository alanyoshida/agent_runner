"""Pedidos de parada de etapa, por thread (design D7 da change add-run-server-and-panel).

O servidor de execuções marca um pedido quando o operador cancela uma execução. Os nós que acompanham o
agente consultam o pedido no laço do driver, que aborta a sessão e devolve "interrompida". O registro
fica em memória: um reinício do servidor o perde, e o pedido precisa ser refeito.

Fora do servidor (no `langgraph dev`, nos testes) ninguém marca pedidos, e a consulta devolve sempre False.
"""

from __future__ import annotations

import threading
from typing import Callable

_lock = threading.Lock()
_requested: set[str] = set()


def request(thread_id: str) -> None:
    with _lock:
        _requested.add(thread_id)


def clear(thread_id: str) -> None:
    with _lock:
        _requested.discard(thread_id)


def requested(thread_id: str) -> bool:
    with _lock:
        return thread_id in _requested


def checker(thread_id: str) -> Callable[[], bool]:
    """Função `should_stop` de uma thread, para entregar ao driver."""
    return lambda: bool(thread_id) and requested(thread_id)
