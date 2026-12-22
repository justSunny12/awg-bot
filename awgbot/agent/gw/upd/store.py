"""store.py — хранилище модуля gw.upd (ключ `st_gw_upd.cmd`).

`cmd` — команда сервера и её ход (JSON; переживает перезапуск — новый процесс доводит команду): `id`, `target`
(тег цели, «v5.0.1»), `digest` (sha256 архива, названный сервером; пусто — не назван), `why` (`fleet | catchup`),
`hold` (держать прежнее до фиксации набора), `tries` (прошлых неудач догона), `prev` (тег, стоявший до команды),
`step` (ступень в работе), `state` (`model.State`), `reason`, `k`, `n`, `detail` (причина неудачи кодом провода и её
данные), `at` (момент последнего шага), `proc` (метка процесса, поставившего ступень), `applied_at` (секунды эпохи —
ступень или откат отданы установщику), `unsure` (исход этого вызова не узнан — судит факт), `revert_to` (тег, на который
возвращаемся), `busy_at` (секунды эпохи — откат принят и не начат: служба хоста занята; от него срок ожидания; начат —
отметки нет), `committed`.
"""
from __future__ import annotations

import json
from typing import ContextManager, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State, table_of

OWNER: Final = "agent.gw.upd"
MODULE: Final = "gw.upd"
CMD: Final = "cmd"

Rec = dict[str, object]


class Store:
    def __init__(self, kernel: Kernel, *, clock: Clock, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def cmd(self) -> Rec:
        """Команда; нет — пусто."""
        with self._kernel.snapshot():
            raw = self._state.get(CMD) or ""
        try:
            got = json.loads(raw) if raw else None
        except ValueError:
            return {}
        return got if isinstance(got, dict) else {}

    def put(self, cmd: Rec) -> None:
        self._state.put(CMD, json.dumps(cmd, ensure_ascii=False, sort_keys=True) if cmd else "", skip_same=True)


__all__ = ["CMD", "MODULE", "OWNER", "Rec", "Store"]
