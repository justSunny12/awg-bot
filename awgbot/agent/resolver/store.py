"""store.py — хранилище модуля resolver: решение администратора и счёт молчаний.

Всё лежит ключами состояния модуля (`st_resolver`) через шов состояния ядра.
Решение администратора — ключ-решение журнала пары: оно едет в копию и в
реплику, и у следующего его пишет только держатель. Поэтому запись идёт
только через шов, на соединении ядра: мимо него журнал пары запись не видит.

Отметки такта (тревога сказана, прошлый такт резолвер молчал) — счётчики:
пишутся «0»/«1», и транзакция с ними помечается счётной, чтобы запись такта
не будила пакет переезда у второго сервера.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, Kernel

DECISION: Final = "private_dns_decision"     # "" | pending | dismissed
ALERTED: Final = "resolver_alerted"          # "1" — об отказе доложено
FAILED: Final = "resolver_failed_once"       # "1" — прошлый такт резолвер молчал, тревоги ещё не было


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx()

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    # ── решение администратора ───────────────────────────────────────────────

    def decision(self) -> str:
        return state.get(self._db.conn(), DECISION) or ""

    def decision_put(self, value: str) -> None:
        # то же значение не пишется: запись того же — всё равно событие журнала пары
        state.put(self._db.conn(), DECISION, value, skip_same=True)

    # ── отметки такта ────────────────────────────────────────────────────────

    def alerted(self) -> bool:
        return state.get(self._db.conn(), ALERTED) == "1"

    def failed(self) -> bool:
        return state.get(self._db.conn(), FAILED) == "1"

    def alerted_put(self, on: bool) -> None:
        if state.put(self._db.conn(), ALERTED, "1" if on else "0", skip_same=True):
            self._kernel.note(COUNTERS)          # отметка — ПОСЛЕ записи

    def failed_put(self, on: bool) -> None:
        if state.put(self._db.conn(), FAILED, "1" if on else "0", skip_same=True):
            self._kernel.note(COUNTERS)
