"""store.py — хранилище модуля gw.rekey (ключи `st_gw_rekey`).

- `state` — запись перехода (JSON): `id`, `phase` (`ready | switched | back | declined`; у `declined` — `why`, код
  причины для повтора), `fp`
  (отпечаток новых ключей), `auto`, `at` (секунды эпохи: от них сроки
  принятых ключей и метки отказа), `go_at` (пришёл `link_go`), `switched_at` (конфиг
  перехода встал: от него срок ответа сервера), `pending` (конфиг перехода ещё не поставлен — обвязка была занята
  или исход постановки неизвестен), `current` (`prev | next` — какой конфиг стоит в поиске), `search_until`,
  `interval`, `next_try`, `dead_at` (момент первого замера «линк мёртв» подряд); момент последнего замера — в памяти
  процесса (`ctx.Ctx.read_at`), не здесь;
- `next` — текст конфига новых ключей (до `link_go` — как прислал сервер, после — собранный конфиг перехода);
- `prev` — текст конфига линка, стоявшего до переключения.

Время записи — часы ядра (секунды эпохи): запись переживает перезапуск агента, и сроки после него те же.
"""
from __future__ import annotations

import json
from typing import ContextManager, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State, table_of

OWNER: Final = "agent.gw.rekey"
MODULE: Final = "gw.rekey"
STATE: Final = "state"
NEXT: Final = "next"
PREV: Final = "prev"

Rec = dict[str, object]


class Store:
    def __init__(self, kernel: Kernel, *, clock: Clock, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def rec(self) -> Rec:
        """Запись перехода; нет — пусто."""
        raw = self.text(STATE)
        try:
            got = json.loads(raw) if raw else None
        except ValueError:
            return {}
        return got if isinstance(got, dict) else {}

    def text(self, key: str) -> str:
        with self._kernel.snapshot():
            return self._state.get(key) or ""

    def put(self, rec: Rec) -> None:
        """Записать переход; пустой — ключ очищается. То же значение не пишется."""
        self._state.put(STATE, json.dumps(rec, ensure_ascii=False, sort_keys=True) if rec else "", skip_same=True)

    def put_text(self, key: str, value: str) -> None:
        self._state.put(key, value, skip_same=True)

    def clear(self) -> None:
        """Перехода нет: запись и оба конфига — прочь."""
        with self.tx():
            self.put({})
            self.put_text(NEXT, "")
            self.put_text(PREV, "")


__all__ = ["MODULE", "NEXT", "OWNER", "PREV", "Rec", "STATE", "Store"]
