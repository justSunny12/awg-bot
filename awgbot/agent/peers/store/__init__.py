"""store — хранилище модуля peers: строки `peer_iface` и ключи живости службы AWG `st_peers`.

Живость — «1» / «0» последнего замера (по ней виден скачок «упала — поднялась»), момент замера,
начало простоя и «1», если за этот простой тревога уже ушла; конец простоя — пустые строки, а не
удаление: так было всегда. Всё это — счётчики: коммит с ними отмечается счётчиком.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import ContextManager, Final

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import COUNTERS, Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.peers.model import IfaceRole
from awgbot.proto import owners

OWNER: Final = "agent.peers"
MODULE: Final = "peers"
SERVER_OK: Final = "last_server_ok"
ALIVE_AT: Final = "alive_at"
DOWN_SINCE: Final = "service_down_since"
DOWN_TOLD: Final = "service_alert_sent"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


@dataclass(frozen=True)
class Row:
    name: str
    role: IfaceRole
    prefix: str
    defined_at: str


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._db: Final = storebase.Store(kernel, module=MODULE)
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self) -> ContextManager[object]:
        return self._db.tx()

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    # ── интерфейсы сверх основного ───────────────────────────────────────────

    def rows(self) -> list[Row]:
        got = self._db.conn().execute(
            "SELECT name, role, subnet_prefix, defined_at FROM peer_iface ORDER BY defined_at, name").fetchall()
        return [Row(str(r[0]), "main" if r[1] == "main" else "moving", str(r[2]), str(r[3])) for r in got]

    def row_put(self, name: str, role: IfaceRole, prefix: str, at: str) -> None:
        self._db.conn().execute(
            "INSERT INTO peer_iface (name, role, subnet_prefix, defined_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET role = excluded.role, subnet_prefix = excluded.subnet_prefix",
            (name, role, prefix, at))

    def row_drop(self, name: str) -> bool:
        return self._db.conn().execute("DELETE FROM peer_iface WHERE name = ?", (name,)).rowcount > 0

    def mains_drop(self) -> bool:
        return self._db.conn().execute("DELETE FROM peer_iface WHERE role = 'main'").rowcount > 0

    # ── живость службы AWG ───────────────────────────────────────────────────

    def _put(self, key: str, value: str) -> None:
        if self._state.put(key, value, skip_same=True):
            self._kernel.note(COUNTERS)                   # отметка — после записи

    def server_ok(self) -> bool | None:
        raw = self._state.get(SERVER_OK)
        return None if raw is None or raw == "" else raw == "1"

    def alive_at(self) -> str:
        return self._state.get(ALIVE_AT) or ""

    def mark(self, ok: bool, at: str) -> None:
        self._put(SERVER_OK, "1" if ok else "0")
        self._put(ALIVE_AT, at)

    def down_since(self) -> str:
        return self._state.get(DOWN_SINCE) or ""

    def down_since_put(self, moment: str) -> None:
        self._put(DOWN_SINCE, moment)

    def down_told(self) -> bool:
        return self._state.get(DOWN_TOLD) == "1"

    def down_told_put(self) -> None:
        self._put(DOWN_TOLD, "1")

    def down_clear(self) -> None:
        """Простой кончился: пустые значения там, где что-то было (ключа нет — ничего не пишется)."""
        if self._state.get(DOWN_SINCE):
            self._put(DOWN_SINCE, "")
        if self._state.get(DOWN_TOLD):
            self._put(DOWN_TOLD, "")


__all__ = ["Row", "Store", "table_of"]
