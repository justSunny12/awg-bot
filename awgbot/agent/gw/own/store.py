"""store.py — хранилище модуля gw.own (ключи `st_gw_own`, значения — записи JSON).

- `base` — последний применённый канон сервера: `{gen, ver, hash, items: {домен: вид}}` (`items` — то, что
  помощник действительно записал);
- `pending` — свои правки, ещё не учтённые в каноне: `{run, n, ev: [[n, домен, вид|del, init]], sent_at}`; пустая
  очередь хранит `run` и `n` — номера правок в пределах запуска только растут;
- `files_print` — отпечаток файлов своих списков на момент последней сверки;
- `error` — поломка последнего применения канона: `{why, broken, detail}` (`why` — код ответа серверу или
  `no_files`);
- `rejected` — что сервер не принял из последнего пакета: `[[домен, причина]]`;
- `deferred` — канон, отложенный до перевыставления обвязки (помощник старого образца);
- `seen` — свои списки по последней сверке (`Own` записью);
- `unfilled` — последний вызов помощника (канон или правка) записал списки, а набор адресов не перестроил
  (`fill_skipped`): `1`; нет записи — нет отметки. Пишут только канон и правка под замком модуля; сверка такта её
  не пишет (такт идёт без замка модуля и переписывал бы её прочитанным раньше значением).
"""
from __future__ import annotations

import json
from typing import ContextManager, Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State, table_of

OWNER: Final = "agent.gw.own"
MODULE: Final = "gw.own"
BASE: Final = "base"
PENDING: Final = "pending"
FILES_PRINT: Final = "files_print"
ERROR: Final = "error"
REJECTED: Final = "rejected"
DEFERRED: Final = "deferred"
SEEN: Final = "seen"
UNFILLED: Final = "unfilled"

Rec = dict[str, object]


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

    def text(self, key: str) -> str:
        with self._kernel.snapshot():
            return self._state.get(key) or ""

    def put(self, key: str, value: Mapping[str, object] | list[object] | None) -> None:
        """Записать значение JSON; пустое — ключ очищается. То же значение не пишется."""
        text = json.dumps(value if isinstance(value, list) else dict(value), ensure_ascii=False, sort_keys=True) \
            if value else ""
        self._state.put(key, text, skip_same=True)

    def put_text(self, key: str, value: str) -> None:
        self._state.put(key, value, skip_same=True)


__all__ = ["BASE", "DEFERRED", "ERROR", "FILES_PRINT", "MODULE", "OWNER", "PENDING", "REJECTED", "SEEN", "Store",
           "UNFILLED"]
