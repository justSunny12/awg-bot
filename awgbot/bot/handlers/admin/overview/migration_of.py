"""migration_of.py — переезд профиля: ссылка записи обзора (`/start migration-<n>`), листание (страница — своя у
каждого профиля), вид `migration_cl` реестра экранов.

Записи — замороженный состав профиля по порядку агента: переехало ли устройство и когда выходило на связь (у
переехавшего — двойник, у прочих — прежняя запись; так отвечает `migration.members`). Счёт в шапке —
`migration.progress` профиля: устройства людей, без шлюзов — и записей шлюзов нет, иначе строк было бы больше, чем
в счёте. Устройство, удалённое между чтениями, — без записи.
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
from awgbot.bot import errors, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.overview import common
from awgbot.bot.keyboards.overview import migration_of as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label, profile
from awgbot.render.clock import Clock
from awgbot.render.overview import migration_of as words
from awgbot.render.overview.rows import SEP
from awgbot.render.textfmt.base import profile_link


async def parts(link: Link, clock: Clock, port: Any, place: Place | None, n: int) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) переезда профиля `n` на запомненной странице чата; профиля нет — отказ наружу."""
    mig = link.of(migration_api.Api, "migration")
    got = reads.batch_ok(await link.batch(link.of(users_api.Api, "users").get.call(n), mig.members.call(n),
                                          mig.progress.call(n)), NO_PROFILE)
    p: Profile = got[0]
    members: list[Member] = [m for m in got[1] if not m.gateway]
    prog: Progress = got[2]
    devices = link.of(devices_api.Api, "devices")
    found = await reads.batched(link, [devices.get.call(m.device) for m in members])
    rows = []
    for m, d in zip(members, found):
        if isinstance(d, RemoteError):
            if errors.why(d) == NO_DEVICE:
                continue
            raise d
        name = device_label.title(d.name, keyed=d.keyed, address=str(d.address))
        rows.append(words.row(name, m.moved, "" if m.seen is None else clock.dt(m.seen)))
    who = profile_link(profile.title(p.name, admin=p.admin), n, common.bot_name(port), admin=p.admin)
    pg = common.paged(rows, place, kb.SCREEN, n,
                      lambda label: words.header(who, int(prog.devices_done), int(prog.devices_total), label), SEP)
    return pg.text, kb.migration_of_kb(n, pg)


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `migration_cl`: профиля нет — экрана нет (вызывающий покажет главную)."""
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
    router = Router(name="admin.overview.migration_of")
    router.callback_query(ClientCB.filter(F.action == kb.ACTION))(on_open)
    return router


__all__ = ["make_router", "on_open", "parts"]
