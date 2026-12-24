"""traffic.py — «📊 Трафик за месяц» у администратора: кнопки прежней версии («📊 Трафик» и «⬅️ Назад» прежнего
экрана РФ-доступа), листание, «⬅️ Назад» трафика профиля и вид `traffic` реестра экранов (ссылки `/start traffic` и
прежняя `traffic_local`).

Итог сервера и трафик через шлюзы вне профилей — `traffic.month_total`; профили — `traffic.months` в порядке агента
(по убыванию расхода); профиль без трафика за месяц — без записи. Профиль, пропавший между чтениями, — без записи:
его страницы уже нет, ссылка вела бы в никуда.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import ProfileMonth, Total
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.handlers.admin.overview import common
from awgbot.bot.keyboards.overview import traffic as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.render import links, profile
from awgbot.render.clock import Clock
from awgbot.render.overview import month
from awgbot.render.overview import traffic as words
from awgbot.render.overview.rows import SEP
from awgbot.render.textfmt.base import deep_link


async def parts(link: Link, clock: Clock, port: Any, place: Place | None) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) экрана на запомненной странице чата."""
    traffic = link.of(traffic_api.Api, "traffic")
    got = reads.batch_ok(await link.batch(traffic.month_total.call(), traffic.months.call()), NO_PROFILE)
    total: Total = got[0]
    used: list[ProfileMonth] = [m for m in got[1] if int(m.month.rx) + int(m.month.tx) > 0]
    people = await common.profiles(link, {int(m.profile) for m in used})
    bot = common.bot_name(port)
    rows = []
    for m in used:
        p = people.get(int(m.profile))
        if p is None:
            continue
        who = deep_link(bot, links.param(links.TRAFFIC, int(p.id)), profile.title(p.name, admin=p.admin))
        rows.append(words.row(who, int(m.month.rx), int(m.month.tx), int(m.rf_month.rx), int(m.rf_month.tx)))

    def header(label: str) -> str:
        return words.header(clock, int(total.month.rx), int(total.month.tx), label, int(total.rf_server.rx),
                            int(total.rf_server.tx), int(total.rf_outside))
    if int(total.month.rx) + int(total.month.tx) == 0:
        return header("") + SEP + month.EMPTY, kb.traffic_kb(common.NONE)
    pg = common.paged(rows, place, kb.SCREEN, 0, header, SEP)
    return pg.text, kb.traffic_kb(pg)


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `traffic`: ссылка — с той страницы, на которой человек был."""
    return await parts(ctx["link"], ctx["clock"], ctx.get("port"), ctx.get("place"))


screens.register(kb.SCREEN, _screen, role=ADMIN)


async def on_menu(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, clock: Clock, port: Any = None,
                  **_: Any) -> None:
    """Кнопки прежней версии, листание и «⬅️ Назад» трафика профиля: диалог сброшен, экран на месте сообщения."""
    shown = await parts(link, clock, port, show.origin(cb)[1])
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.overview.traffic")
    router.callback_query(Menu.filter(F.action.in_((kb.SCREEN, kb.OLD))))(on_menu)
    return router


__all__ = ["make_router", "on_menu", "parts"]
