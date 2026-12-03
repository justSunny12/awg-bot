"""Счёт запросов к базе: трассировка соединений ядра (`sqlite3.Connection.set_trace_callback`).

Считаются выборки (`SELECT`): начала и концы снимков и транзакций от числа записей не зависят и счёт не
искажают.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.kernel.db import Kernel


class Queries:
    def __init__(self) -> None:
        self.sql: list[str] = []

    def reset(self) -> None:
        self.sql.clear()

    def selects(self) -> int:
        return sum(1 for s in self.sql if s.lstrip().upper().startswith(("SELECT", "WITH")))


def traced(monkeypatch: Any) -> Queries:
    """Каждое соединение, которое ядро отдаёт потоку, пишет свои запросы в общий счёт."""
    seen = Queries()
    real = Kernel.conn

    def conn(self: Kernel) -> Any:
        c = real(self)
        c.set_trace_callback(seen.sql.append)
        return c
    monkeypatch.setattr(Kernel, "conn", conn)
    return seen


__all__ = ["Queries", "traced"]
