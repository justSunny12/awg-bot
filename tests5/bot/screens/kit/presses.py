"""Доходит ли нажатие до обработчика: цепочки фильтров маршрутов роли и разбор данных кнопки этими цепочками.

Общее у сторожей «кнопка без обработчика» эталонов экранов (`test_buttons_handled.py`) и уведомлений
(`tests5/bot/events/test_buttons_reach.py`): кнопка под сообщением или в его тексте разбирается фильтром данных хоть
одного маршрута, чей фильтр роли — по цепочке маршрутизаторов — пропускает роль чата; дверь `go:<параметр>` ещё и
ведёт у этой роли на экран. Фильтры шага диалога считаются пройденными: кнопка, которую разбирает только шаг
диалога, всё равно не «устаревшая».
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from typing import Any

from aiogram import Router
from aiogram.filters.callback_data import CallbackQueryFilter
from aiogram.types import CallbackQuery, User

from awgbot.bot import links, routers
from awgbot.bot.filters import RoleFilter
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.render import links as grammar
from awgbot.render.textfmt import rich

BUTTON = re.compile(r"\[[^\[\]|]* \| ([^\]\s]+)\]|<tg-button [^<>]*\bdata=\"([^\"]+)\"")    # под сообщением и в тексте
NOT_PRESSES = ("http", "tg:", "copy")
_DOORS = {ADMIN: links.parse_admin, CLIENT: links.parse_client, INVITED: links.parse_guest}

Chain = tuple[Any, ...]                      # фильтры маршрутизаторов сверху вниз и фильтры обработчика


def chains(r: Router, above: Chain = ()) -> Iterator[Chain]:
    """Цепочки фильтров нажатий: фильтр роли может стоять на любом маршрутизаторе выше обработчика."""
    own = above + tuple(f.callback for f in (r.callback_query._handler.filters or []))
    for h in r.callback_query.handlers:
        yield own + tuple(f.callback for f in (h.filters or []))
    for sub in r.sub_routers:
        yield from chains(sub, own)


def handlers(word: str) -> list[Chain]:
    """Цепочки всех маршрутов роли установки `word`, кроме ответа на устаревшую кнопку: он разбирает всё."""
    return [c for top in routers.routers_for(word) if top.name != "stale" for c in chains(top)]


def leads(data: str, role: str) -> bool:
    """Дверь `go:<параметр>` ведёт у роли на экран: маршрут у дверей один на всех, и сам по себе он не говорит ничего."""
    to = data.removeprefix(rich.GO)
    return grammar.is_list(to) or to == grammar.REFRESH and role == ADMIN or _DOORS[role](to) is not None


async def taken(data: str, handlers: Sequence[Chain], role: str) -> bool:
    """Нажатие с данными `data` в чате роли `role` разбирает хоть одна цепочка, а дверь ещё и ведёт на экран."""
    if data.startswith(rich.GO) and not leads(data, role):
        return False
    cb = CallbackQuery(id="1", from_user=User(id=1, is_bot=False, first_name="a"), chat_instance="x", data=data)
    for chain in handlers:
        datas = [f for f in chain if isinstance(f, CallbackQueryFilter)]
        if not datas:
            continue
        if any(isinstance(f, RoleFilter) and role not in f.roles for f in chain):
            continue
        if all([await f(cb) for f in datas]):
            return True
    return False


__all__ = ["BUTTON", "NOT_PRESSES", "Chain", "chains", "handlers", "leads", "taken"]
