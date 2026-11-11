"""store.py — хранилище модуля health: ключи состояния `st_health`.

Вид значений прежний — их читают экраны, копия и второй сервер пары:
- живость службы AWG — «1» / «0»: отметка монитора (по ней виден скачок
  «упала — поднялась») и отметка показа (её пишет и кнопка обновления, монитор
  её не читает);
- простой — момент его начала и «1», если за этот простой тревога уже ушла;
  конец простоя — пустые строки, а не удаление: так было всегда;
- метка старта службы — строкой, какой её дала служба хоста;
- последний замер ресурсов — JSON прежнего вида с моментом замера `ts`;
- серии тревог ресурса — числа строкой и «1» / «0» взведённой тревоги.

Всё это — счётчики, а не данные пользователей: коммит с ними отмечается
счётчиком (отметка «снимок устарел» у второго сервера пары на них не
ставится), то же значение не пишется вовсе.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from awgbot.agent.health.model import Resource
from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, Kernel

SERVER_OK: Final = "last_server_ok"
SHOWN_OK: Final = "server_ok_view"
DOWN_SINCE: Final = "service_down_since"
DOWN_TOLD: Final = "service_alert_sent"
STARTED: Final = "service_started_at"
METRICS: Final = "host_metrics"


def _flag(raw: str | None) -> bool | None:
    return None if raw is None else raw == "1"


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    # Ключи названы прямо в обращениях к шву, а не параметром помощника: так их
    # видит сторож реестра владения.

    def _con(self) -> sqlite3.Connection:
        return self._db.conn()

    def _wrote(self, wrote: bool) -> None:
        if wrote:
            self._kernel.note(COUNTERS)                   # отметка — ПОСЛЕ записи

    # ── живость службы AWG ───────────────────────────────────────────────────

    def server_ok(self) -> bool | None:
        """Отметка монитора; `None` — монитор ещё не мерил."""
        return _flag(state.get(self._con(), SERVER_OK))

    def server_ok_put(self, ok: bool) -> None:
        self._wrote(state.put(self._con(), SERVER_OK, "1" if ok else "0", skip_same=True))

    def shown_ok(self) -> bool | None:
        """Что показывать: отметка показа, без неё — монитора; `None` — ни одной."""
        raw = state.get(self._con(), SHOWN_OK)
        return _flag(raw if raw is not None else state.get(self._con(), SERVER_OK))

    def shown_ok_put(self, ok: bool) -> None:
        self._wrote(state.put(self._con(), SHOWN_OK, "1" if ok else "0", skip_same=True))

    # ── простой ──────────────────────────────────────────────────────────────

    def down_since(self) -> str:
        return state.get(self._con(), DOWN_SINCE) or ""

    def down_since_put(self, moment: str) -> None:
        self._wrote(state.put(self._con(), DOWN_SINCE, moment, skip_same=True))

    def down_told(self) -> bool:
        return state.get(self._con(), DOWN_TOLD) == "1"

    def down_told_put(self) -> None:
        self._wrote(state.put(self._con(), DOWN_TOLD, "1", skip_same=True))

    def down_clear(self) -> None:
        """Простой кончился: пустые значения там, где что-то было (ключа нет —
        ничего не пишется, как прежде)."""
        if state.get(self._con(), DOWN_SINCE):
            self._wrote(state.put(self._con(), DOWN_SINCE, "", skip_same=True))
        if state.get(self._con(), DOWN_TOLD):
            self._wrote(state.put(self._con(), DOWN_TOLD, "", skip_same=True))

    # ── метка старта ─────────────────────────────────────────────────────────

    def started(self) -> str | None:
        return state.get(self._con(), STARTED)

    def started_put(self, mark: str) -> None:
        self._wrote(state.put(self._con(), STARTED, mark, skip_same=True))

    # ── замер ресурсов ───────────────────────────────────────────────────────

    def metrics(self) -> str:
        """JSON последнего замера; замера не было — пусто."""
        return state.get(self._con(), METRICS) or ""

    def metrics_put(self, raw: str) -> None:
        self._wrote(state.put(self._con(), METRICS, raw, skip_same=True))

    # ── серии тревог ресурса ─────────────────────────────────────────────────

    def streak(self, resource: Resource) -> tuple[int, int, bool]:
        """(превышений подряд, нормы подряд, тревога взведена)."""
        con = self._con()
        return (int(state.get(con, f"res_hi_{resource}") or 0), int(state.get(con, f"res_lo_{resource}") or 0),
                state.get(con, f"res_alert_{resource}") == "1")

    def streak_put(self, resource: Resource, hi: int, lo: int) -> None:
        con = self._con()
        self._wrote(state.put(con, f"res_hi_{resource}", str(hi), skip_same=True))
        self._wrote(state.put(con, f"res_lo_{resource}", str(lo), skip_same=True))

    def armed_put(self, resource: Resource, armed: bool) -> None:
        self._wrote(state.put(self._con(), f"res_alert_{resource}", "1" if armed else "0", skip_same=True))
