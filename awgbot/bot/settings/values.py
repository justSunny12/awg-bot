"""values.py — значения ключей настроек для показа: одно чтение `settings.get` на экран, ответ — по объявлению ключа.

Агент отдаёт значение, как оно лежит в файле, без умолчаний: ключа нет или он пуст — действует умолчание объявления,
его и показываем. Записанное руками не принято — агент отдаёт действующее (о непринятом администратору уже сказано
событием).
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Setting, Value
from awgbot.bot.agent import Link
from awgbot.proto.client import Call


class Values:
    def __init__(self, got: Iterable[Value]) -> None:
        self._by = {str(v.key): v for v in got}

    def _word(self, s: Setting[Any]) -> str | None:
        v = self._by[s.key]
        return None if v.kind in ("absent", "null") else str(v.text)

    def on(self, s: Setting[bool]) -> bool:
        word = self._word(s)
        return s.default if word is None else word == "true"

    def num(self, s: Setting[int]) -> int:
        word = self._word(s)
        return s.default if word is None else int(word)

    def text(self, s: Setting[str]) -> str:
        word = self._word(s)
        return s.default if word is None else word


def call(link: Link, *settings: Setting[Any]) -> Call:
    """Чтение ключей одним вызовом — в пачку экрана."""
    got: Call = link.of(settings_api.Api, "settings").get.call([s.key for s in settings])
    return got


async def read(link: Link, *settings: Setting[Any]) -> Values:
    return Values(await link.of(settings_api.Api, "settings").get([s.key for s in settings]))


async def put(link: Link, s: Setting[Any], word: str) -> None:
    await link.of(settings_api.Api, "settings").set(s.key, word)


__all__ = ["Values", "call", "put", "read"]
