"""traffic.py — «Трафик» за месяц у администратора: дверь главной (вид `traffic` реестра), листание, кнопки прежней
версии («📊 Трафик» и «⬅️ Назад» прежнего экрана РФ-доступа).

Итог сервера и трафик через шлюзы вне профилей — `traffic.month_total`; профили — `traffic.months` в порядке агента
(по убыванию расхода); профиль без трафика за месяц — без строки. Профиль, пропавший между чтениями, — без строки:
его страницы уже нет, дверь вела бы в никуда.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import ProfileMonth, Total
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.handlers.admin.overview import common
from awgbot.bot.handlers.admin.overview.common import flow
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.keyboards.overview import traffic as kb
from awgbot.bot.middleware import ADMIN, arrows_of, gateways_of
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.render.clock import Clock
from awgbot.render.overview import month
from awgbot.render.overview import traffic as words


async def parts(link: Link, clock: Clock, place: Place | None, *, arrows: bool,
                gateways: bool) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, панель) экрана на запомненной странице чата; `arrows` — трафик частями ↑ и ↓, `gateways` — «🛰» в панели."""
    traffic = link.of(traffic_api.Api, "traffic")
    got = reads.batch_ok(await link.batch(
        traffic.month_total.call(), traffic.months.call(), link.of(users_api.Api, "users").list.call("name", 0, reads.PAGE)), NO_PROFILE)
    total: Total = got[0]
    used: list[ProfileMonth] = [m for m in got[1] if flow(m.month) > 0]
    people = await reads.profiles(link, {int(m.profile) for m in used}, got[2])
    chunk, cur, pages = paging.cut([m for m in used if int(m.profile) in people], paging.page_of(place, kb.SCREEN))
    rows = [month.row(kb.door(int(m.profile), words.entry(common.name(people[int(m.profile)]))), flow(m.month),
                      flow(m.rf_month), reads.updown(m.month, arrows)) for m in chunk]
    text = words.page(steps(ADMIN), clock, rows, kb.turns(cur, pages), used=flow(total.month), rf=flow(total.rf_server),
                      beyond=int(total.rf_outside), at=(cur, pages), split=reads.updown(total.month, arrows),
                      rf_split=reads.updown(total.rf_server, arrows))
    return text, common.under(gateways)


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `traffic`: дверь главной — с той страницы, на которой человек был."""
    return await parts(ctx["link"], ctx["clock"], ctx.get("place"), arrows=arrows_of(ctx), gateways=gateways_of(ctx))


screens.register(kb.SCREEN, _screen, role=ADMIN)


async def on_menu(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, clock: Clock, arrows: bool = False,
                  gateways: bool = False, **_: Any) -> None:
    """Листание, шаг пути и кнопки прежней версии: диалог сброшен, экран на месте сообщения."""
    shown = await parts(link, clock, show.origin(cb)[1], arrows=arrows, gateways=gateways)
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.overview.traffic")
    router.callback_query(Menu.filter(F.action.in_((kb.SCREEN, kb.OLD))))(on_menu)
    return router


__all__ = ["make_router", "on_menu", "parts"]
