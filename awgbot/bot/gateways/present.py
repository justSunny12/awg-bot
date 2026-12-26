"""present.py — признак «шлюзы есть»: от него зависит вкладка «🛰» в панели под каждым экраном администратора.

Перечень слотов читать на каждый экран незачем, поэтому признак лежит в хранилище бота, а вход держит его в памяти.
Сверяют его на каждом привете агента и сразу после действия, которым шлюз появился или ушёл: иначе вкладка первого шлюза
ждала бы перезапуска, а вкладка снятого последнего вела бы на пустой экран.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from awgbot.agent.slots import api as slots_api
from awgbot.bot.agent import Link
from awgbot.bot.store import Db, meta

log = logging.getLogger("awgbot.bot.gateways.present")


async def look(link: Link, db: Db) -> bool:
    """Признак по перечню слотов агента — в хранилище; `True` — сменился. Агент не ответил — остаётся последний
    известный: устаревший признак панели вреда не делает. Чтение — от имени вызывающего."""
    try:
        present = len(await link.of(slots_api.Api, "slots").list()) > 0
    except Exception as e:                                       # noqa: BLE001 — панель по последнему известному
        log.warning("перечень шлюзов не получен от агента (%s) — панель по последнему известному", type(e).__name__)
        return False
    if await db.run(meta.gateways) == present:
        return False
    await db.run(meta.set_gateways, present)
    return True


async def changed(link: Link, db: Db, data: dict[str, Any]) -> None:
    """Шлюз появился или ушёл этим нажатием: признак — в хранилище, в памяти входа (`gate`) и в данных этого обновления,
    чтобы экран после действия вышел уже с верной панелью."""
    if not await look(link, db):
        return
    data["gateways"] = await db.run(meta.gateways)
    forget: Callable[[], None] | None = getattr(data.get("gate"), "forget", None)
    if forget is not None:
        forget()


__all__ = ["changed", "look"]
