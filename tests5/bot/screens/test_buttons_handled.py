"""Кнопка без обработчика: данные каждой кнопки эталонов под сценарием разбирает фильтр данных кнопок одного из
маршрутов роли (кроме ответа на устаревшую кнопку); фильтры роли и шага диалога считаются пройденными. Кроме
закрытого перечня `unhandled.txt` — кнопок, ведущих в ещё не написанные разделы: перечень закрыт в обе стороны,
и строка, чья кнопка уже обрабатывается, — тоже провал (перечень только убывает).

Цена ошибки: на экране, который показан человеку, кнопка, которая отвечает «кнопка устарела» и не делает ничего.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from aiogram import Router
from aiogram.filters.callback_data import CallbackQueryFilter
from aiogram.types import CallbackQuery, User

from awgbot.bot import routers
from tests5.bot.screens import test_catalog
from tests5.bot.screens.kit import catalog

LISTED = Path(__file__).with_name("unhandled.txt")
ROLE = {"admin": "server", "client": "server", "guest": "server", "gateway": "gateway"}
_BUTTON = re.compile(r"\[[^\[\]|]* \| ([^\]\s]+)\]")
_NOT_PRESSES = ("http", "tg:", "copy")


def _handlers(r: Router) -> Iterator[Any]:
    yield from r.callback_query.handlers
    for sub in r.sub_routers:
        yield from _handlers(sub)


async def _taken(data: str, handlers: list[Any]) -> bool:
    cb = CallbackQuery(id="1", from_user=User(id=1, is_bot=False, first_name="a"), chat_instance="x", data=data)
    for h in handlers:
        own = [f.callback for f in (h.filters or []) if isinstance(f.callback, CallbackQueryFilter)]
        if own and all([await f(cb) for f in own]):
            return True
    return False


async def unhandled() -> set[str]:
    """«<файл эталонов> <префикс:действие>» кнопок эталонов под сценарием, которых не разбирает ни один маршрут."""
    covered = {s.id for m in test_catalog.SCENARIOS for s in m.SHOTS}
    out: set[str] = set()
    for name in catalog.FILES:
        handlers = [h for top in routers.routers_for(ROLE[name]) if top.name != "stale" for h in _handlers(top)]
        datas = {m.group(1) for sid, (_, block) in catalog.load(name).items() if sid in covered
                 for m in _BUTTON.finditer(block)}
        for data in sorted(datas):
            if data == "hd" or data.startswith(_NOT_PRESSES):
                continue
            if not await _taken(data, handlers):
                out.add(f"{name} {':'.join(data.split(':')[:2])}")
    return out


def _listed() -> set[str]:
    return {line.strip() for line in LISTED.read_text().splitlines() if line.strip() and not line.startswith("#")}


async def test_every_button_under_a_scenario_is_handled_but_the_listed_ones():
    assert await unhandled() == _listed()
