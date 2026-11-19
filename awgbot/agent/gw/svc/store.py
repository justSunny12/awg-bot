"""store.py — хранилище модуля gw.svc (ключи `st_gw_svc`, значения — записи JSON).

- `local` — свои серверы SMB после обзора: записи провода `{t, n, h, p, a}`;
- `peer` — применённые записи соседей: `{hash, items}`;
- `error` — поломка последнего применения записей соседей: `{why, broken, detail}`;
- `pending` — записи соседей, не применённые из-за обвязки (помощника не было): `{hash, items}` — повтор тактом;
- `seen` — SMB в туннеле по последнему такту (`Smb` записью).
"""
from __future__ import annotations

import json
from typing import ContextManager, Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.gw.svc"
MODULE: Final = "gw.svc"
LOCAL: Final = "local"
PEER: Final = "peer"
ERROR: Final = "error"
PENDING: Final = "pending"
SEEN: Final = "seen"

Rec = dict[str, object]


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, clock: Clock, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def _raw(self, key: str) -> object:
        with self._kernel.snapshot():
            raw = self._state.get(key) or ""
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    def obj(self, key: str) -> Rec:
        got = self._raw(key)
        return got if isinstance(got, dict) else {}

    def arr(self, key: str) -> list[object]:
        got = self._raw(key)
        return got if isinstance(got, list) else []

    def put(self, key: str, value: Mapping[str, object] | list[object] | None) -> None:
        """Записать значение JSON; `None` — ключ очищается. То же значение не пишется."""
        if value is None:
            text = ""
        else:
            text = json.dumps(value if isinstance(value, list) else dict(value), ensure_ascii=False, sort_keys=True)
        self._state.put(key, text, skip_same=True)


__all__ = ["ERROR", "LOCAL", "MODULE", "OWNER", "PEER", "PENDING", "SEEN", "Store", "table_of"]
