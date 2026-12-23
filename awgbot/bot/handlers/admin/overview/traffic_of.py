"""traffic_of.py — трафик профиля за месяц по устройствам: ссылка записи «📊 Трафик» и карточек (`/start
traffic-<n>`, хвост «-t» прежней версии — тот же экран), листание (страница — своя у каждого профиля), вид
`traffic_dev` реестра экранов.

Устройства — с ненулевым трафиком, по убыванию расхода (порядок показа считает бот); значок состояния — тот же, что
у кнопки устройства (`device_label.icon`: шлюз, причины закрытия, непредъявленный код передачи, связь). Профиля нет
— всплывашка, сообщение на месте; по ссылке — главная (реестр экрана не собирает).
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
from awgbot.bot import errors, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.overview import common
from awgbot.bot.keyboards.overview import traffic_of as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label, profile
from awgbot.render.clock import Clock
from awgbot.render.overview import month
from awgbot.render.overview import traffic_of as words
from awgbot.render.overview.rows import SEP
from awgbot.render.textfmt.base import profile_link


def _used(u: DeviceUsage) -> int:
    return int(u.month.rx) + int(u.month.tx)


async def parts(link: Link, clock: Clock, port: Any, place: Place | None, n: int) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) трафика профиля `n` на запомненной странице чата; профиля нет — отказ наружу."""
    traffic = link.of(traffic_api.Api, "traffic")
    devices = link.of(devices_api.Api, "devices")
    got = reads.batch_ok(await link.batch(
        link.of(users_api.Api, "users").get.call(n), traffic.month.call(n), traffic.of_devices.call(n),
        link.of(blocks_api.Api, "blocks").devices.call(n), devices.list.call(n, 0, reads.PAGE)), NO_PROFILE)
    p: Profile = got[0]
    usage: Usage = got[1]
    closures: list[DeviceClosure] = got[3]
    listed = {int(d.id): d for d in await reads.devices_all(link, n, got[4])}
    reasons = {int(c.device): set(c.reasons) for c in closures}
    per: list[DeviceUsage] = sorted((u for u in got[2] if _used(u) > 0 and int(u.device) in listed),
                                    key=lambda u: -_used(u))
    rows = []
    for u in per:
        d = listed[int(u.device)]
        icon = device_label.icon(gateway=d.gateway, reasons=reasons.get(int(d.id), set()), handover=d.handover,
                                 online=u.online)
        rows.append(words.row(icon, device_label.title(d.name, keyed=d.keyed, address=str(d.address)),
                              int(u.month.rx), int(u.month.tx), int(u.rf_month.rx), int(u.rf_month.tx)))
    who = profile_link(profile.title(p.name, admin=p.admin), n, common.bot_name(port), admin=p.admin)

    def header(label: str) -> str:
        return words.header(clock, int(usage.month.rx), int(usage.month.tx), who, label, int(usage.rf_month.rx),
                            int(usage.rf_month.tx))
    if int(usage.month.rx) + int(usage.month.tx) == 0:
        return header("") + SEP + month.EMPTY, kb.traffic_of_kb(n, common.NONE)
    pg = common.paged(rows, place, kb.SCREEN, n, header, SEP)
    return pg.text, kb.traffic_of_kb(n, pg)


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `traffic_dev`: профиля нет — экрана нет (вызывающий покажет главную)."""
    try:
        return await parts(ctx["link"], ctx["clock"], ctx.get("port"), ctx.get("place"), ref)
    except RemoteError as e:
        if errors.why(e) == NO_PROFILE:
            return None
        raise


screens.register(kb.SCREEN, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  port: Any = None, **_: Any) -> None:
    """Листание и кнопка прежней версии: экран на месте сообщения; профиля нет — всплывашка."""
    try:
        shown = await parts(link, clock, port, show.origin(cb)[1], callback_data.client_id)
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
