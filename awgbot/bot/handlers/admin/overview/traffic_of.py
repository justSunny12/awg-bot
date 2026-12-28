"""traffic_of.py — трафик профиля за месяц по устройствам: строка «Трафика», листание (страница — своя у каждого профиля),
вид `traffic_dev` реестра экранов (ссылки `/start traffic-<n>`, с хвостом «-t» — тоже).

Устройства — с ненулевым трафиком, по убыванию расхода (порядок показа считает бот); значок состояния — тот же, что
у двери устройства в списках (`device_label.icon`: шлюз, причины закрытия, непредъявленный код передачи, связь). Профиля
нет — всплывашка, сообщение на месте; по ссылке — главная (реестр экрана не собирает).
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import DeviceClosure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers.admin.overview import common
from awgbot.bot.handlers.admin.overview.common import flow
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.keyboards.devices import listing as device_kb
from awgbot.bot.keyboards.overview import terms as kb_terms
from awgbot.bot.keyboards.overview import traffic_of as kb
from awgbot.bot.middleware import ADMIN, arrows_of, gateways_of
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label
from awgbot.render.clock import Clock
from awgbot.render.overview import month, terms
from awgbot.render.overview import traffic_of as words
from awgbot.render.textfmt.fit import Step


async def parts(link: Link, clock: Clock, place: Place | None, n: int, *, arrows: bool,
                gateways: bool) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, панель) трафика профиля `n` на запомненной странице чата; профиля нет — отказ наружу; `arrows` — трафик
    частями ↑ и ↓, `gateways` — «🛰» в панели."""
    traffic = link.of(traffic_api.Api, "traffic")
    got = reads.batch_ok(await link.batch(
        link.of(users_api.Api, "users").get.call(n), traffic.month.call(n), traffic.of_devices.call(n),
        link.of(blocks_api.Api, "blocks").devices.call(n), link.of(devices_api.Api, "devices").list.call(n, 0, reads.PAGE)), NO_PROFILE)
    p: Profile = got[0]
    usage: Usage = got[1]
    closures: list[DeviceClosure] = got[3]
    listed = {int(d.id): d for d in await reads.devices_all(link, n, got[4])}
    reasons = {int(c.device): frozenset(c.reasons) for c in closures}
    per: list[DeviceUsage] = sorted((u for u in got[2] if flow(u.month) > 0 and int(u.device) in listed),
                                    key=lambda u: -flow(u.month))
    chunk, cur, pages = paging.cut(per, paging.page_of(place, kb.SCREEN, n))
    rows = []
    for u in chunk:
        d = listed[int(u.device)]
        icon = device_label.icon(gateway=d.gateway, reasons=reasons.get(int(d.id), frozenset()), handover=d.handover,
                                 online=u.online)
        label = words.entry(icon, device_label.title(d.name, keyed=d.keyed, address=str(d.address)))
        rows.append(month.row(device_kb.door(label, int(d.id), guest=False), flow(u.month), flow(u.rf_month),
                              reads.updown(u.month, arrows)))
    path = (*steps(ADMIN), Step(terms.TRAFFIC, Menu(action=kb_terms.TRAFFIC).pack()), Step(common.name(p), subject=True))
    text = words.page(path, clock, common.card(p), rows, kb.turns(n, cur, pages), used=flow(usage.month),
                      rf=flow(usage.rf_month), removed=flow(usage.removed),
                      removed_gateways=flow(usage.removed_gateways), at=(cur, pages),
                      split=reads.updown(usage.month, arrows), rf_split=reads.updown(usage.rf_month, arrows),
                      removed_split=reads.updown(usage.removed, arrows),
                      removed_gateways_split=reads.updown(usage.removed_gateways, arrows))
    return text, common.under(gateways)


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `traffic_dev`: профиля нет — экрана нет (вызывающий покажет главную)."""
    try:
        return await parts(ctx["link"], ctx["clock"], ctx.get("place"), ref, arrows=arrows_of(ctx), gateways=gateways_of(ctx))
    except RemoteError as e:
        if errors.why(e) == NO_PROFILE:
            return None
        raise


screens.register(kb.SCREEN, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  arrows: bool = False, gateways: bool = False, **_: Any) -> None:
    """Строка «Трафика» и листание: экран на месте сообщения; профиля нет — всплывашка."""
    try:
        shown = await parts(link, clock, show.origin(cb)[1], callback_data.client_id, arrows=arrows, gateways=gateways)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.overview.traffic_of")
    router.callback_query(ClientCB.filter(F.action == kb.ACTION))(on_open)
    return router


__all__ = ["make_router", "on_open", "parts"]
