"""entry.py — поле ввода экрана шлюза: что спрашивает, как разбирает, чем пишет. Экран объявляет свои поля (`declare`), а
спросить, принять и вернуться на экран умеет один обработчик (`handlers/admin/gateways/entry.py`).

Приём введённого и его исход — `bot/typed.py`, как у настроек (`bot/settings/section.py`), только поле — у слота, а не у
раздела. Имя поля — оно же действие кнопки, которая ввод открывает. Отказ записи: `section.Bad` — ввод жив,
`section.Shut` — вводить больше нечего.
Введённое списком может лечь не всё — `section.Partly`: годное уже записано и видно на экране, не принятое названо поимённо, ввод
жив.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final

from aiogram.types import Message

from awgbot.bot.agent import Link
from awgbot.bot.settings import section


@dataclass(frozen=True)
class Entry:
    """`name` — действие кнопки, `kind` — вид экрана-хозяина (он же — куда вернуться), `back` — действие кнопки этого
    экрана, `row` — подпись строки, где видно введённое. `seen` — что прочитать для приглашения `ask`, `parse` —
    введённое в значение (`section.Bad` — переспрос), `put` — запись; её ответ — подписи строк, которые подсветить вместо
    `row`. `refused` — отказы агента словами. `hide` — подпись кнопки «➕ …» хозяина, которую ввод заменяет. `then` —
    введённое не конец, а шаг: вместо возврата на экран — следующий слой (сообщение, данные обновления, слот, значение);
    `put` тогда только проверяет."""
    name: str
    kind: str
    back: str
    row: str
    seen: Callable[[Link, int], Awaitable[Any]]
    ask: Callable[[Any], section.Blocks]
    parse: Callable[[str], Any]
    put: Callable[[Link, int, Any], Awaitable[section.Marks]]
    refused: section.Refused = field(default_factory=dict)
    hide: str = ""
    then: Callable[[Message, dict[str, Any], int, Any], Awaitable[None]] | None = None


_ENTRIES: Final[dict[str, Entry]] = {}


def declare(e: Entry) -> Entry:
    if e.name in _ENTRIES:
        raise ValueError(e.name)
    _ENTRIES[e.name] = e
    return e


def of(name: str) -> Entry:
    return _ENTRIES[name]


def known() -> frozenset[str]:
    return frozenset(_ENTRIES)


__all__ = ["Entry", "declare", "known", "of"]
