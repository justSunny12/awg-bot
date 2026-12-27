"""store.py — хранилище модуля settings: последние принятые из файлов значения (`st_settings`).

Одна запись — JSON «ключ → значение, как в файле». Нужна она старту: файл, который правили руками и сломали, или
значение вне правил иначе опустили бы ключ на умолчание, а хост — на настройки, которых человек не ставил. Секретов
в файлах настроек агента нет.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Callable, Final, Mapping

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.kernel.state import State, table_of

OWNER: Final = "agent.settings"
MODULE: Final = "settings"
ACCEPTED: Final = "settings_accepted"


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def accepted(self) -> dict[str, object] | None:
        """Последние принятые значения; записи ещё нет или она не читается — `None`."""
        raw = self._state.get(ACCEPTED)
        if raw is None:
            return None
        try:
            got = json.loads(raw)
        except ValueError:
            return None
        return got if isinstance(got, dict) else None

    def accepted_put(self, now: Callable[[], Mapping[str, object]]) -> str:
        """Записать принятое, если оно не то, что лежит; ответ — чем база отказала (пусто — легло). `now` — снимок памяти:
        под замком записи он берётся заново, иначе из двух сверок разных потоков последним лёг бы более старый."""
        try:
            if self._state.get(ACCEPTED) != _text(now()):
                with self._kernel.tx(immediate=True, owner=MODULE):
                    self._state.put(ACCEPTED, _text(now()), skip_same=True)
        except (sqlite3.Error, WriteBusy) as e:
            return type(e).__name__
        return ""


def _text(values: Mapping[str, object]) -> str:
    return json.dumps(dict(values), ensure_ascii=False, sort_keys=True, default=str)


__all__ = ["ACCEPTED", "MODULE", "OWNER", "Store"]
