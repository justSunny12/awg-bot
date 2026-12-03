"""expiring.py — «🟡 Истекают» у администратора: кнопка главной и вид `expiring` реестра экранов (ссылка
`/start expiring`, возврат после продления из списка). Страница — `paging`: листание отдаёт нажатие заново, ссылка
открывает ту страницу, на которой человек был.

Строка на профиль — имя ссылкой на карточку, остаток и конец; кнопка «⏱ Имя» — продление прямо из списка (экран
продления и возврат сюда — у продления). Строки и кнопки страницы — одни и те же профили.

Чего бот не решает: кому подписка «истекает» и в каком порядке — `subscription.expiring` (порог по длине периода,
ближайшие первыми); настоящий конец — `Sub.end_shown`.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Expiring, Sub
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import paging, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.handlers.admin.profiles import common
from awgbot.bot.keyboards.profiles import expiring as kb
from awgbot.bot.lists import page as pages
from awgbot.bot.store import Db
from awgbot.render.clock import Clock
from awgbot.render.profiles import expiring as words
from awgbot.render.textfmt.base import profile_link

PAGE: Final = 200                    # страница `users.list`: наибольшая, что принимает договор
_NONE: Final = pages.Page(text="", cur=0, total=1, start=0, stop=0)     # пустой список: ни кнопок, ни листания


async def _names(link: Link, wanted: set[int], first: Any) -> dict[int, Profile]:
    """Профили набора по номеру — страницами `users.list` по очереди, пока не нашлись все; `first` — первая
    страница, пришедшая пачкой."""
    users = link.of(users_api.Api, "users")
    found: dict[int, Profile] = {}
    page = first
    while True:
        found.update({int(p.id): p for p in page.items if int(p.id) in wanted})
        if page.next is None or len(found) == len(wanted):
            return found
        page = await users.list("name", int(page.next), PAGE)


async def parts(link: Link, clock: Clock, port: Any, chat: int, *,
                empty: bool = True) -> tuple[str, InlineKeyboardMarkup] | None:
    """(текст, клавиатура) списка на запомненной странице чата; никто не истекает и `empty` ложно — `None`
    (продление из списка тогда возвращает в карточку)."""
    sub_api = link.of(subscription_api.Api, "subscription")
    soon: list[Expiring] = await sub_api.expiring()
    shown = await _rows(link, clock, port, soon) if soon else []
    if not shown:
        return (words.empty(), kb.expiring_kb([], _NONE)) if empty else None
    pg = pages.paged([r[2] for r in shown], paging.page_of(chat, kb.SCREEN),
                     header=lambda label: words.header(len(shown), label), sep=words.SEP, gap=words.SEP,
                     max_rows=kb.PER_PAGE)
    return pg.text, kb.expiring_kb([(n, name) for n, name, _ in shown], pg)


async def _rows(link: Link, clock: Clock, port: Any, soon: list[Expiring]) -> list[tuple[int, str, str]]:
    """(профиль, имя, строка) по порядку агента; профиль, который пропал или стал бессрочным между чтениями, —
    без строки."""
    sub_api = link.of(subscription_api.Api, "subscription")
    numbers = [int(e.profile) for e in soon]
    got = common.batch_ok(await link.batch(sub_api.list.call(numbers),
                                           link.of(users_api.Api, "users").list.call("name", 0, PAGE)))
    subs: dict[int, Sub] = {int(s.profile): s for s in got[0]}
    people = await _names(link, set(numbers), got[1])
    bot = common.bot_name(port)
    shown: list[tuple[int, str, str]] = []           # профиль, имя, строка
    for e in soon:
        n = int(e.profile)
        p, sub = people.get(n), subs.get(n)
        if p is None or sub is None or sub.end_shown is None:
            continue
        who = profile_link(p.name, n, bot, admin=p.admin)
        shown.append((n, p.name, words.row(clock, who, int(e.left_s), sub.end_shown)))
    return shown


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `expiring`: ссылка `/start expiring` — с той страницы, на которой человек был."""
    return await parts(ctx["link"], ctx["clock"], ctx.get("port"), int(ctx.get("chat_id") or 0))


screens.register(kb.SCREEN, _screen)


async def on_menu(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, clock: Clock, port: Any = None,
                  **_: Any) -> None:
    """«🟡 Истекают» главной, листание и «⬅️ Отмена» продления из списка: диалог сброшен, список на месте."""
    await state.clear()
    shown = await parts(link, clock, port, show.origin(cb)[1])
    if shown is not None:
        await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.profiles.expiring")
    router.callback_query(Menu.filter(F.action == kb.SCREEN))(on_menu)
    return router


__all__ = ["make_router", "parts"]
