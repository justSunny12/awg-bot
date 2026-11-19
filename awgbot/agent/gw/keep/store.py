"""store.py — хранилище модуля gw.keep (ключи `st_gw_keep`).

- `base` — отпечаток блока при первой установке (мерило «человек ничего не правил»);
- `synced` — «1»: блок хоть раз ушёл серверу или применён;
- `acked` — отпечаток, который сервер подтвердил (`keep_ok`);
- `ask` — висящий вопрос о блоке с сервера: `{"why", "at", "from", "other", "hash", "items"}` (секрет: ящик с
  паролем);
- `answered` — отпечаток серверного блока, на который человек ответил;
- `sent` — последний ушедший счёт линка: `{"at", "due", "sum", "month", "hash"}`;
- `fw_pending` — «1»: SSH-доступ из копии записан, обвязка ещё не перевыставлена.

Запись — только в своей транзакции (`tx`).
"""
from __future__ import annotations

import json
from typing import ContextManager, Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.gw.keep"
MODULE: Final = "gw.keep"
BASE: Final = "base"
SYNCED: Final = "synced"
ACKED: Final = "acked"
ASK: Final = "ask"
ANSWERED: Final = "answered"
SENT: Final = "sent"
FW_PENDING: Final = "fw_pending"

Rec = dict[str, object]


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, clock: Clock, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(immediate=True, owner=MODULE)

    def _text(self, key: str) -> str:
        with self._kernel.snapshot():
            return self._state.get(key) or ""

    def _obj(self, key: str) -> Rec:
        raw = self._text(key)
        try:
            got = json.loads(raw) if raw else {}
        except ValueError:
            return {}
        return got if isinstance(got, dict) else {}

    def _put(self, key: str, value: str) -> None:
        self._state.put(key, value, skip_same=True)

    def _put_obj(self, key: str, rec: Mapping[str, object] | None) -> None:
        self._put(key, json.dumps(dict(rec), ensure_ascii=False, sort_keys=True) if rec else "")

    def base(self) -> str:
        return self._text(BASE)

    def base_put(self, digest: str) -> None:
        self._put(BASE, digest)

    def synced(self) -> bool:
        return bool(self._text(SYNCED))

    def synced_put(self) -> None:
        self._put(SYNCED, "1")

    def acked(self) -> str:
        return self._text(ACKED)

    def acked_put(self, digest: str) -> None:
        self._put(ACKED, digest)

    def ask(self) -> Rec:
        got = self._obj(ASK)
        return got if got.get("why") else {}

    def ask_put(self, rec: Mapping[str, object] | None) -> None:
        self._put_obj(ASK, rec)

    def answered(self) -> str:
        return self._text(ANSWERED)

    def answered_put(self, digest: str) -> None:
        self._put(ANSWERED, digest)

    def sent(self) -> Rec:
        return self._obj(SENT)

    def sent_put(self, rec: Mapping[str, object]) -> None:
        self._put_obj(SENT, rec)

    def fw_pending(self) -> bool:
        return bool(self._text(FW_PENDING))

    def fw_pending_put(self, on: bool) -> None:
        self._put(FW_PENDING, "1" if on else "")


__all__ = ["ACKED", "ANSWERED", "ASK", "BASE", "FW_PENDING", "MODULE", "OWNER", "SENT", "SYNCED", "Store", "table_of"]
