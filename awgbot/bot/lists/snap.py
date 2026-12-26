"""snap.py — экран снимка списка события (итог действия, отчёт, уведомление): то, что не влезло в ответ, из
хранилища бота (`store.snaps`).

Есть у администратора, пользователя и гостя; незнакомцу его нет. Открыть снимок можно только из чата, где он создан:
это правило о сообщениях самого бота, а не о предмете. Вид — богатый экран: путь (главная роли, экран-источник, если
снимок его знает, — `source`), шапка снимка с моментом события, строки страницами в тексте, листание по кругу, панель
роли. Кнопок «назад» и «в меню» нет: туда ведут путь и панель. Протух, вытеснен, нет или чужой — путь, почему, панель.

Страница — не больше строк, чем у таблицы богатого экрана (`paging`), и не выше экрана телефона (`page`); номер
страницы помнит `paging` по месту показа. Ссылка открывает снимок с первой страницы; с меткой «-n» (из уведомления
или следа) — новым сообщением внизу, листание — на месте. Данные — на момент события, поэтому «сейчас» в шапке нет.

Администратору список шлюзов читается для панели (и имени шлюза в пути); не узнать — панель без шлюзов и шаг без
шлюза: снимок лежит у бота и открывается и тогда, когда агент молчит.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Final

from aiogram.types import InlineKeyboardMarkup, Message

from awgbot.agent.access.model import Who
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.bot import links, paging, reads, screens, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ListCB
from awgbot.bot.keyboards import bar
from awgbot.bot.keyboards import common as kb
from awgbot.bot.lists import page as pages
from awgbot.bot.lists import snapshot, source
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db, expiry, snaps
from awgbot.render import lists as words
from awgbot.render.clock import Clock
from awgbot.render.links import Link as Param
from awgbot.render.textfmt.fit import Step

KIND: Final = snapshot.KIND
ROLES: Final = (ADMIN, CLIENT, INVITED)
SCREEN: Final = f"ls_{KIND}"            # имя списка для памяти страниц и листания (`PageCB.screen`)
SLOTS_S: Final = 5.0                    # чтение шлюзов для панели: зависший агент не держит экран
_PROBE: Final = ListCB(kind=KIND, key="k" * snaps.KEY_LEN)


def known(kind: str, role: str) -> bool:
    """Снимок — единственный вид «всего списка»: ссылки на прежние виды открывают экраны разделов или главную."""
    return kind == KIND and role in ROLES


async def _slots(link: Link | None) -> Sequence[Slot] | None:
    if link is None:
        return None
    got = await reads.tried(link.of(slots_api.Api, "slots").list(), limit=SLOTS_S)
    return None if isinstance(got, Exception) else list(got)


def _under(role: str, section: bar.Section, slots: Sequence[Slot] | None) -> InlineKeyboardMarkup:
    got = bar.bar(role, section, gateways=bool(slots), at_root=False)
    assert got is not None                               # у ролей снимка панель есть
    return got


def _door(param: str) -> str | None:
    bare, _new = links.strip_new(param)
    return bare if links.is_screen(bare) else None


def _height(table: bool) -> Callable[[str], int]:
    def high(row: str) -> int:
        if not table:
            return pages.tall(row, pages.WIDE)
        cells = words.pair(row)
        return pages.tall(row if cells is None else f"{cells[0]}  {cells[1]}", pages.CELLS)
    return high


def _pages(rows: list[str], table: bool, steps: Sequence[Step], top: str) -> list[list[str]]:
    """Страницы строк: без листания — до `paging.WHOLE` строк, с ним — до `paging.ROWS`; в пределах сообщения и высоты
    экрана телефона (путь — одна строка, шапка — сколько займёт, ряд листания — одна)."""
    probe = words.snap_page(steps, top, "", kb.turns(SCREEN, 0, 0, 2, _PROBE), words.page_label(98, 99))
    head_len, ents = pages.visible(probe) + 2, pages.entities(probe)
    room = pages.LINES - 1 - pages.tall(top, pages.WIDE)
    high = _height(table)
    whole = pages.split(rows, head_len, "\n", paging.WHOLE, ents, lines=room, height=high)
    if len(whole) == 1:
        return whole
    return pages.split(rows, head_len, "\n", paging.ROWS, ents, lines=room - 1, height=high)


async def render(key: str, *, role: str, place: Place, db: Db, clock: Clock, page: int = 0, link: Link | None = None,
                 who: Who | None = None, **_: Any) -> screens.Parts | None:
    """(текст, панель) снимка `key` на странице `page` (зажимается) или None — роли снимка нет."""
    if role not in ROLES:
        return None
    found = await db.run(snaps.get, key, place.chat, now=clock.now) if key else None
    slots = await _slots(link) if role == ADMIN else None
    home = bar.steps(role)
    if not isinstance(found, snaps.Snap):
        said = words.SNAP_GONE if found is None else words.snap_stale(
            words.when(clock, found.at), found.why, snaps.PER_CHAT, expiry.TTL_S // 86400)
        return words.snap_gone(home, said), _under(role, "home", slots)
    src = source.of(found.back, role, slots, None if who is None or who.profile is None else int(who.profile))
    steps = (*home, *src.steps)
    rows = [words.doors(r, _door) for r in found.rows]
    table = words.tabled(rows)
    top = words.snap_head(found.title, found.n or len(found.rows), words.when(clock, found.at))
    chunks = _pages(rows, table, steps, top)
    cur = min(max(int(page or 0), 0), len(chunks) - 1)
    turns = kb.turns(SCREEN, 0, cur, len(chunks), ListCB(kind=KIND, key=found.key))
    text = words.snap_page(steps, top, words.snap_rows(chunks[cur], table), turns, words.page_label(cur, len(chunks)))
    return text, _under(role, src.section, slots)


async def first_page(ref: Param, *, role: str, place: Place, **ctx: Any) -> screens.Parts | None:
    """Снимок по ссылке — с первой страницы; None — вида у роли нет."""
    if not known(ref.kind, role):
        return None
    paging.forget(place, SCREEN)
    return await render(ref.key, role=role, place=place, **ctx)


async def open_link(message: Message, db: Db, ref: Param, **data: Any) -> bool:
    """Вход из `/start list-…` (`ref` — разобранная ссылка; `data` — данные обновления как есть): команда убирается из
    чата (служебная — и когда вида нет), снимок — на месте живого меню или, с меткой «-n», новым сообщением. False —
    вида у роли нет: вызывающий покажет главную."""
    await tidy.forget_secret(message)
    parts = await first_page(ref, place=Place.of(message), db=db, **data)
    if parts is None:
        return False
    await show.show_parts(message, db, *parts, new=ref.new)
    return True


__all__ = ["KIND", "ROLES", "SCREEN", "first_page", "known", "open_link", "render"]
