"""store.py — хранилище модуля firewall: запись о пробе входа и отметка «вход открыт всем».

Идущая проба (`fw_trial`) и итог последней (`fw_trial_last`) — JSON в ключах состояния модуля
(`st_firewall`). Запись читают и закрывают разные процессы (команда терминала начала, такт агента узнал
исход), поэтому «прочитал — решил — записал» идёт одной транзакцией с замком записи (`tx(immediate=True)`).
`until` и `at` — секунды эпохи; `phase: "starting"` — запись занята началом пробы, пробная таблица ещё
не встала; `phase: "confirming"` — подтверждение начато, настройки уже пишутся. Отметка
`ssh_open_unresolved_seen` — состав имён (через запятую, по алфавиту), о котором уже сказано, что вход
снаружи открыт всем (логическое имя «уже сказано» — `firewall.open_told`).
"""
from __future__ import annotations

import json
from typing import Any, ContextManager, Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.firewall"
MODULE: Final = "firewall"
TRIAL: Final = "fw_trial"
LAST: Final = "fw_trial_last"
OPEN_SEEN: Final = "ssh_open_unresolved_seen"

Rec = dict[str, Any]


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False) -> ContextManager[object]:
        return self._kernel.tx(immediate=immediate, owner=MODULE)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def _load(self, key: str) -> Rec | None:
        raw = self._state.get(key) or ""
        try:
            got = json.loads(raw) if raw else None
        except ValueError:
            return None
        return got if isinstance(got, dict) and got.get("id") else None

    def _save(self, key: str, rec: Rec | None) -> None:
        text = json.dumps(rec, ensure_ascii=False, sort_keys=True) if rec is not None else ""
        self._state.put(key, text, skip_same=True)

    def trial(self) -> Rec | None:
        return self._load(TRIAL)

    def trial_put(self, rec: Rec | None) -> None:
        self._save(TRIAL, rec)

    def last(self) -> Rec | None:
        return self._load(LAST)

    def last_put(self, rec: Rec) -> None:
        self._save(LAST, rec)

    def open_seen(self) -> str:
        return self._state.get(OPEN_SEEN) or ""

    def open_seen_put(self, names: str) -> None:
        self._state.put(OPEN_SEEN, names, skip_same=True)

    def open_clear(self) -> None:
        if self.open_seen():
            self._state.put(OPEN_SEEN, "", skip_same=True)


__all__ = ["LAST", "MODULE", "OPEN_SEEN", "OWNER", "Rec", "Store", "TRIAL", "table_of"]
