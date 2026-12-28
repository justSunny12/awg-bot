"""migration_of.py — переезд профиля: строка обзора, листание (страница — своя у каждого профиля), вид `migration_cl`
реестра экранов (ссылка `/start migration-<n>`).

Строки — замороженный состав профиля по порядку агента: переехало ли устройство и когда выходило на связь (у
переехавшего — двойник, у прочих — прежняя запись; так отвечает `migration.members`). Счёт в пути —
`migration.progress` профиля: устройства людей, без шлюзов — и строк шлюзов нет, иначе их было бы больше, чем
в счёте. Имена — по устройствам страницы; удалённое между чтениями — без строки.
Профиля нет — всплывашка, сообщение на месте; по ссылке — главная.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import Member, Progress
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers.admin.overview import common
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.keyboards.devices import listing as device_kb
from awgbot.bot.keyboards.overview import migration_of as kb
from awgbot.bot.keyboards.overview import terms as kb_terms
from awgbot.bot.middleware import ADMIN, gateways_of
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label
from awgbot.render.clock import Clock
from awgbot.render.overview import migration_of as words
from awgbot.render.overview import terms
from awgbot.render.textfmt.fit import Step


async def parts(link: Link, clock: Clock, place: Place | None, n: int, *, gateways: bool) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, панель) переезда профиля `n` на запомненной странице чата; профиля нет — отказ наружу; `gateways` — «🛰» в
    панели."""
    mig = link.of(migration_api.Api, "migration")
    got = reads.batch_ok(await link.batch(
        link.of(users_api.Api, "users").get.call(n), mig.members.call(n), mig.progress.call(n)), NO_PROFILE)
    p: Profile = got[0]
    prog: Progress = got[2]
    members: list[Member] = [m for m in got[1] if not m.gateway]
    chunk, cur, pages = paging.cut(members, paging.page_of(place, kb.SCREEN, n))
    device = link.of(devices_api.Api, "devices").get
    rows = []
    for m, d in zip(chunk, await reads.batched(link, [device.call(m.device) for m in chunk])):
        if isinstance(d, RemoteError):
            if errors.why(d) == NO_DEVICE:
                continue
            raise d
        label = terms.moving(device_label.title(d.name, keyed=d.keyed, address=str(d.address)), moved=m.moved)
        rows.append((device_kb.door(label, int(m.device), guest=False), device_label.seen(clock, online=False, last=m.seen)))
    path = (*steps(ADMIN), Step(terms.MIGRATION, Menu(action=kb_terms.MIGRATION).pack()), Step(common.name(p), subject=True))
    text = words.page(path, common.card(p), rows, kb.turns(n, cur, pages), done=int(prog.devices_done),
                      total=int(prog.devices_total), at=(cur, pages))
    return text, common.under(gateways)


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `migration_cl`: профиля нет — экрана нет (вызывающий покажет главную)."""
    try:
        return await parts(ctx["link"], ctx["clock"], ctx.get("place"), ref, gateways=gateways_of(ctx))
    except RemoteError as e:
        if errors.why(e) == NO_PROFILE:
            return None
        raise


screens.register(kb.SCREEN, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  gateways: bool = False, **_: Any) -> None:
    """Строка обзора и листание: экран на месте сообщения; профиля нет — всплывашка."""
    try:
        shown = await parts(link, clock, show.origin(cb)[1], callback_data.client_id, gateways=gateways)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.overview.migration_of")
    router.callback_query(ClientCB.filter(F.action == kb.ACTION))(on_open)
    return router


__all__ = ["make_router", "on_open", "parts"]
