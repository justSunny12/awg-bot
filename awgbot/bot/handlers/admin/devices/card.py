"""card.py — карточка устройства у администратора (вид `dev` реестра): нажатие на устройство в любом списке, кнопка
прежнего образца «Данные для подключения», ссылка `/start dev-<n>` (и с меткой «-n»), «✖️ Отмена» ввода имени и
предела.

Карточка — одной пачкой: устройство, его расход, стороны, причины закрытия, переключатель доступа через шлюзы и
состояние учёта этого доступа. Администратору агент отдаёт все причины, скрытые от владельца тоже. Строка доступа
через шлюзы — когда доступ включён и владельцу разрешён, или трафик через шлюзы в месяце был. «⬅️ Назад» — туда,
откуда устройство видно: без профиля, свои устройства или карточка профиля-владельца.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE
from awgbot.agent.routing import api as routing_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.bot import reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards.devices import card as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import card as words
from awgbot.render.devices.terms import manual

OPEN = ("open", "connect_menu")     # нажатие в списке и «Данные для подключения» прежнего образца


async def parts(link: Link, clock: Clock, who: Who, n: int, port: Any = None) -> screens.Parts:
    """(текст, клавиатура) карточки; устройства нет — отказ наружу."""
    devices = link.of(devices_api.Api, "devices")
    traffic = link.of(traffic_api.Api, "traffic")
    got = reads.batch_ok(await link.batch(
        devices.get.call(n), traffic.of_device.call(n), devices.parties.call(n),
        link.of(blocks_api.Api, "blocks").device.call(n), link.of(routing_api.Api, "routing").device.call(n),
        traffic.rf_state.call()), NO_DEVICE)
    d, u, parties, closure, switch, rf_state = got
    rf = int(u.rf_month.rx) + int(u.rf_month.tx)
    reasons = frozenset(closure.reasons)
    f = words.AdminFacts(
        name=issue.title(d), address=str(d.address), owner=common.owner_head(port, who, d, parties),
        online=bool(u.online), seen=u.last_handshake, rx=int(u.month.rx), tx=int(u.month.tx), limit=int(u.limit),
        profile_limit=int(u.profile_limit), rf=rf if rf or (rf_state.enabled and switch.allowed) else None,
        reasons=reasons, holder=None if parties.holder is None else reads.person(parties.holder),
        handover=bool(d.handover), keyed=bool(d.keyed))
    return words.admin(clock, f), kb.admin_kb(n, gen=bool(d.keyed), unblock=bool(manual(reasons)),
                                               back=common.back_cb(who, d))


async def _screen(ref: int, *, who: Who, link: Link, clock: Clock, port: Any = None, **_: Any) -> screens.Parts | None:
    """Вид `dev`: устройства нет — экрана нет (вызывающий покажет главную)."""
    try:
        return await parts(link, clock, who, ref, port)
    except RemoteError as e:
        if read.gone(e):
            return None
        raise


screens.register(common.CARD, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                  clock: Clock, port: Any = None, **_: Any) -> None:
    """Карточка на месте сообщения, прежний диалог закрыт; устройства нет — всплывашка, сообщение на месте."""
    try:
        shown = await parts(link, clock, who, callback_data.device_id, port)
    except RemoteError as e:
        await read.refused(cb, e, read.GONE)
        return
    await state.clear()
    await show.edit(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.card")
    router.callback_query(DeviceCB.filter(F.action.in_(OPEN)))(on_open)
    return router


__all__ = ["make_router", "parts"]
