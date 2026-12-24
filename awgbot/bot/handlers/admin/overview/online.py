"""online.py — «📶 Онлайн» у администратора: кнопка прежней версии, листание и вид `online` реестра экранов (ссылка
счётчика главной и «обновлено … 🔄» этого экрана — перерисовка на месте с той же страницы).

Шлюзы — сверху: линк шлюза, который отвечает (`slots.links`, `ok`), — запись «🛰 имя [шлюз]» ссылкой на карточку
слота; устройства шлюзов в `traffic.online` не входят. Устройство без профиля — «без профиля» вместо имени.
Устройство, удалённое между чтениями, — без записи: его уже нет на связи. Шлюзы показываются, только когда на связи
есть кто-то из людей: никого — «никто не подключён» (так в карте экрана).
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, Device
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Resources
from awgbot.agent.slots import api as slots_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Online
from awgbot.bot import errors, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.handlers.admin.overview import common
from awgbot.bot.keyboards.overview import online as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label, links, profile
from awgbot.render.clock import Clock
from awgbot.render.overview import online as words
from awgbot.render.overview.rows import SEP
from awgbot.render.textfmt.base import deep_link, profile_link


async def _alive(link: Link, online: list[Online]) -> list[tuple[Online, Device]]:
    """Записи на связи с их устройствами; удалённое между чтениями — без записи, прочий отказ — наружу."""
    devices = link.of(devices_api.Api, "devices")
    got = await reads.batched(link, [devices.get.call(r.device) for r in online])
    out: list[tuple[Online, Device]] = []
    for r, d in zip(online, got):
        if isinstance(d, RemoteError):
            if errors.why(d) == NO_DEVICE:
                continue
            raise d
        out.append((r, d))
    return out


async def parts(link: Link, clock: Clock, port: Any, place: Place | None) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) экрана на запомненной странице чата."""
    slots = link.of(slots_api.Api, "slots")
    got = reads.batch_ok(await link.batch(
        link.of(traffic_api.Api, "traffic").online.call(), slots.list.call(), slots.links.call(),
        link.of(health_api.Api, "health").resources.call()), NO_DEVICE)
    res: Resources | None = got[3]
    shown = await _alive(link, got[0])
    bot = common.bot_name(port)
    tail = SEP + words.refreshed(clock, bot, None if res is None else res.at)
    if not shown:
        return words.header(0, 0, "") + SEP + words.EMPTY + tail, kb.online_kb(common.NONE)
    names = {int(s.id): str(s.name) for s in got[1]}
    rows = [words.gateway(deep_link(bot, links.param(links.GW, int(ln.slot)), names.get(int(ln.slot), "")),
                          str(ln.gateway_addr)) for ln in got[2] if ln.ok is True]
    people = await common.profiles(link, {int(r.profile) for r, _ in shown if r.profile is not None})
    for r, d in shown:
        name = device_label.title(d.name, keyed=d.keyed, address=str(d.address))
        p = None if r.profile is None else people.get(int(r.profile))
        who = words.NOBODY if p is None else profile_link(profile.title(p.name, admin=p.admin), int(p.id), bot,
                                                          admin=p.admin)
        rows.append(words.device(deep_link(bot, links.param(links.DEV, int(d.id)), name), who, str(d.address)))
    n_profiles = len({int(r.profile) for r, _ in shown if r.profile is not None})
    pg = common.paged(rows, place, kb.SCREEN, 0, lambda label: words.header(n_profiles, len(shown), label), SEP,
                      tail)
    return pg.text, kb.online_kb(pg)


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `online`: ссылка и «обновлено … 🔄» — с той страницы, на которой человек был."""
    return await parts(ctx["link"], ctx["clock"], ctx.get("port"), ctx.get("place"))


screens.register(kb.SCREEN, _screen, role=ADMIN)


async def on_menu(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, clock: Clock, port: Any = None,
                  **_: Any) -> None:
    """Кнопка прежней версии и листание: диалог сброшен, экран на месте сообщения."""
    shown = await parts(link, clock, port, show.origin(cb)[1])
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.overview.online")
    router.callback_query(Menu.filter(F.action == kb.SCREEN))(on_menu)
    return router


__all__ = ["make_router", "on_menu", "parts"]
