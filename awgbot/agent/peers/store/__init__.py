"""store — хранилище модуля peers: строки `peer_iface` и ключи живости службы AWG `st_peers`.

Живость — «1» / «0» последнего замера (по ней виден скачок «упала — поднялась»), момент замера,
начало простоя и «1», если за этот простой тревога уже ушла; конец простоя — пустые строки, а не
удаление: так было всегда. Отметки приёмов модели интерфейса из файла, о которых событие уже ушло, — `{имя
интерфейса: отметка}` одним ключом (`left_told`). Всё это — счётчики: коммит с ними отмечается счётчиком.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import ContextManager, Final, Iterable

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State, table_of
from awgbot.agent.peers.model import IfaceRole

OWNER: Final = "agent.peers"
MODULE: Final = "peers"
SERVER_OK: Final = "last_server_ok"
ALIVE_AT: Final = "alive_at"
DOWN_SINCE: Final = "service_down_since"
DOWN_TOLD: Final = "service_alert_sent"
LEFT_TOLD: Final = "iface_left_told"


def _role(raw: object) -> IfaceRole:
    return "main" if raw == "main" else "old" if raw == "old" else "moving"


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
        return [Row(str(r[0]), _role(r[1]), str(r[2]), str(r[3])) for r in got]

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
        self._state.put(key, value, skip_same=True)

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

    # ── приём модели интерфейса из файла ────────────────────────────────────

    def _told(self) -> dict[str, str]:
        raw = self._state.get(LEFT_TOLD) or ""
        try:
            got = json.loads(raw) if raw else {}
        except ValueError:
            return {}                            # не прочитать — как не сказано: лишнее слово лучше молчания
        return {k: v for k, v in got.items() if isinstance(v, str)} if isinstance(got, dict) else {}

    def left_told(self, iface: str) -> str | None:
        """Отметка приёма, о котором событие уже ушло; не уходило — `None`."""
        return self._told().get(iface)

    def left_told_put(self, iface: str, stamp: str, keep: Iterable[str]) -> None:
        """Отметка сказанного приёма; отметки интерфейсов не из `keep` (их больше нет) — прочь."""
        names = set(keep) | {iface}
        told = {k: v for k, v in self._told().items() if k in names}
        told[iface] = stamp
        self._put(LEFT_TOLD, json.dumps(told, sort_keys=True, separators=(",", ":")))


__all__ = ["Row", "Store"]
