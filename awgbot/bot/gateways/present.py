"""present.py — признак вкладки «🛰» в панели под каждым экраном администратора: есть шлюз или доступ через шлюзы развёрнут
на сервере. Развёрнутому без шлюзов вкладка нужна не меньше: в ней подключают первый.

Спрашивать агента на каждый экран незачем, поэтому признак лежит в хранилище бота, а вход держит его в памяти.
Сверяют его на каждом привете агента, после событий, которыми шлюз или развёрнутый доступ появляется и уходит, и сразу
после такого действия: иначе вкладка ждала бы перезапуска, а вкладка снятого последнего шлюза на неразвёрнутом доступе
вела бы на пустой экран.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Final

from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots import api as slots_api
from awgbot.bot.agent import Link
from awgbot.bot.store import Db, meta
from awgbot.proto.client import options

log = logging.getLogger("awgbot.bot.gateways.present")

# с: самопроверка доступа бывает у службы хоста, а признака ждут старт процесса и доставка событий
ENGINE_S: Final = 5.0


async def _told(op: str, asked: Awaitable[bool]) -> bool | None:
    """Ответ агента на `op`; не ответил — `None`: «не узнать», а не «нет»."""
    try:
        return await asked
    except Exception as e:                                       # noqa: BLE001 — панель по последнему известному
        log.warning("%s: агент не ответил (%s) — панель по последнему известному", op, type(e).__name__)
        return None


async def _slots(link: Link) -> bool:
    return len(await link.of(slots_api.Api, "slots").list()) > 0


async def _provisioned(link: Link) -> bool:
    # срок — и самому вызову: иначе он держал бы место у агента и после того, как ждать перестали
    with options(dl=int(ENGINE_S * 1000)):
        got = await asyncio.wait_for(link.of(routing_api.Api, "routing").engine(), ENGINE_S)
    return bool(got.provisioned)


async def _tab(link: Link) -> bool | None:
    """Быть ли вкладке; `None` — не узнать. Шлюз есть — о доступе не спрашивают."""
    slots = await _told("slots.list", _slots(link))
    if slots:
        return True
    provisioned = await _told("routing.engine", _provisioned(link))
    if provisioned:
        return True
    return False if slots is False and provisioned is False else None


async def look(link: Link, db: Db) -> bool:
    """Признак по ответам агента — в хранилище; `True` — сменился. Не узнать — остаётся последний известный: устаревший
    признак панели вреда не делает. Чтения — от имени вызывающего."""
    tab = await _tab(link)
    if tab is None or await db.run(meta.gateways) == tab:
        return False
    await db.run(meta.set_gateways, tab)
    return True


async def changed(link: Link, db: Db, data: dict[str, Any]) -> None:
    """Шлюз или развёрнутый доступ появился или ушёл этим нажатием: признак — в хранилище, в памяти входа (`gate`) и в
    данных этого обновления, чтобы экран после действия вышел уже с верной панелью. В данные он идёт и тогда, когда
    хранилище уже знает: событие о том же приходит раньше ответа действия, а данные взяты до него."""
    moved = await look(link, db)
    data["gateways"] = await db.run(meta.gateways)
    if not moved:
        return
    forget: Callable[[], None] | None = getattr(data.get("gate"), "forget", None)
    if forget is not None:
        forget()


__all__ = ["ENGINE_S", "changed", "look"]
