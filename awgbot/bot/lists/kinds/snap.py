"""snap.py — вид `snap`: снимок списка события (итог действия, отчёт, уведомление), который не влез, — из
хранилища бота (`store.snaps`). Есть у обеих установок и у всех ролей; открыть снимок можно только из чата, где
он создан: это правило о сообщениях самого бота, а не о предмете.

Шапка — «<заголовок> · <N> · стр. k из m · от 27.10 14:05 (UTC+3)»: данные на момент события, а не открытия.
«Назад» — на экран-источник, если снимок его знает, иначе «в меню» роли того, кто смотрит. Протухший или
вытесненный — «больше не хранится» с причиной, чужой или несуществующий — «этого списка больше нет»."""
from __future__ import annotations

from typing import Any

from awgbot.bot import ui
from awgbot.bot.lists import ANY_BRANCH, Kind, View, register
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.bot.store import Db, expiry, snaps
from awgbot.render import lists as words
from awgbot.render.clock import Clock

NAME = "snap"
ROLES = (ADMIN, CLIENT, INVITED)


async def snap(ref: int, key: str, chat: int, *, db: Db, clock: Clock, **ctx: Any) -> View:
    found = await db.run(snaps.get, key, chat, now=clock.now) if key else None
    if found is None:
        return View(title="", empty=words.SNAP_GONE, live=False)
    if isinstance(found, snaps.Stale):
        gone = words.snap_stale(words.when(clock, found.at), found.why, snaps.PER_CHAT, expiry.TTL_S // 86400)
        return View(title="", empty=gone, live=False)
    n = found.n or len(found.rows)
    return View(title=found.title, rows=list(found.rows), count=str(n) if n else "",
                back=ui.back(found.back) if found.back else None, live=False, empty=words.SNAP_GONE,
                at=words.snap_at(clock, found.at))


KIND = register(Kind(NAME, ANY_BRANCH, ROLES, snap))

__all__ = ["KIND", "NAME", "ROLES", "snap"]
