"""store.py — хранилище модуля gw.join (ключи `st_gw_join`).

- `join` — запись сопряжения (JSON, секрет): `id`, `slot`, `version` (выпуск, названный сервером), `expires` (срок
  токена, секунды эпохи), `host`, `link_port`, `channel_port`, `phase` (`pairing | accepted | linked | refused |
  done`), `accepted_at` (момент подтверждения кода), `acked` (сервер принял `join_done` — больше не шлём), `why`,
  `refused_why`, `need`, `detail` (причина кодом и её данные), `name` (имя слота), `tok_pub` (открытый ключ
  шлюзовой стороны токена: по нему видно, что линк ушёл с ключей токена), `eph_priv`, `eph_pub` (эфемерная пара
  сессий сопряжения — до линка на постоянных ключах: после верного кода сервер ведёт сессию только с тем ключом, чей
  код ввели);
- `first_start` — момент первого запуска после установки;
- `installed_sent` — момент, когда серверу ушло «установлен» (или сопряжение сказало итог своим словом).
"""
from __future__ import annotations

import json
from typing import ContextManager, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.gw.join"
MODULE: Final = "gw.join"
JOIN: Final = "join"
FIRST_START: Final = "first_start"
INSTALLED_SENT: Final = "installed_sent"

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

    def text(self, key: str) -> str:
        with self._kernel.snapshot():
            return self._state.get(key) or ""

    def join(self) -> Rec:
        """Запись сопряжения; нет — пусто."""
        raw = self.text(JOIN)
        try:
            got = json.loads(raw) if raw else None
        except ValueError:
            return {}
        return got if isinstance(got, dict) else {}

    def join_put(self, rec: Rec) -> None:
        """Записать сопряжение; пустое — ключ очищается. То же значение не пишется."""
        self._state.put(JOIN, json.dumps(rec, ensure_ascii=False, sort_keys=True) if rec else "", skip_same=True)

    def put_text(self, key: str, value: str) -> None:
        self._state.put(key, value, skip_same=True)


__all__ = ["FIRST_START", "INSTALLED_SENT", "JOIN", "MODULE", "OWNER", "Rec", "Store", "table_of"]
