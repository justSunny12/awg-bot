"""transfer.py — «🔀 Передать» у администратора: перенос устройства в другой профиль (из «без профиля», между
профилями, себе и от себя) и «➕ Слот и перенести», когда мест у профиля нет.

Куда можно — `devices.move_targets` (профили-владельцы, кроме нынешнего, порядком списка администратора); некуда —
всплывашка. Экран выбора открывает диалог (метка — вид и номер устройства), он помнит имя, прежнего владельца и имена
профилей выбора — итогу: между действием и показом бот агента не читает. Перенос исполняется только из диалога;
мест нет — агент отказывает (`no_seat`), и экран спрашивает про слот, а диалог остаётся. Исход неизвестен
(`errors.unsure`) — карточка, прочитанная заново, с этой строкой; диалог закрыт. «➕ Слот и перенести» —
одно действие: место прибавляет сам перенос под замком агента (`add_slot`), поэтому двойное касание и предел,
изменённый между вопросом и ответом, второго места не добавят. Уведомления получателю, донору и держателю — агент.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_SEAT, OWN_DEVICE, Device, Parties, Target
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, errors, links, outcome, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, ReassignCB
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers.admin.devices import card, common
from awgbot.bot.keyboards.devices import transfer as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import profile as profile_words
from awgbot.render.clock import Clock
from awgbot.render.devices import terms
from awgbot.render.devices import transfer as words
from awgbot.render.textfmt.base import profile_link

KIND: Final = "adm_dev_move"        # вид диалога переноса
TITLE: Final = "title"              # имя устройства — итогу
FROM: Final = "from"                # прежний владелец (HTML) — итогу
TO: Final = "to"                    # номер профиля → его имя ссылкой (HTML) — итогу
REFUSED: Final = {**common.REFUSED, **common.PROFILE_GONE, OWN_DEVICE: words.ALREADY_THERE}


async def on_ask(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 port: Any = None, **_: Any) -> None:
    """Выбор профиля на месте карточки; некуда — всплывашка, карточка на месте."""
    n = callback_data.device_id
    try:
        got = await common.sides(link, n, link.of(devices_api.Api, "devices").move_targets.call(n))
    except RemoteError as e:
        await read.refused(cb, e, read.GONE)
        return
    d: Device = got[0]
    parties: Parties = got[1]
    targets: list[Target] = got[2]
    if not targets:
        await errors.tell(cb, terms.NO_TARGETS)
        return
    bot = links.bot_name(port)
    mine = int(who.profile or 0)
    labels = [(int(t.profile), profile_words.title(t.name, admin=int(t.profile) == mine)) for t in targets]
    names = {str(p): profile_link(label, p, bot, admin=p == mine) for p, label in labels}
    await state.clear()
    await dialog.opened(state, KIND, n)
    await state.update_data({TITLE: issue.title(d), TO: names,
                             FROM: common.owner_head(port, who, d, parties) or terms.NO_OWNER})
    await show.edit(cb, db, words.move_ask(issue.title(d), common.owner_link(port, who, d, parties)),
                    kb.move_kb(n, labels))
    await cb.answer()


async def _slot(cb: CallbackQuery, db: Db, link: Link, port: Any, n: int, p: int) -> None:
    """Мест у профиля нет — спросить про слот; диалог переноса остаётся открытым."""
    try:
        got = reads.batch_ok(await link.batch(link.of(users_api.Api, "users").get.call(p),
                                              link.of(devices_api.Api, "devices").seats.call(p)), NO_PROFILE)
    except RemoteError as e:
        await errors.refused(cb, e, REFUSED)
        return
    prof: Profile = got[0]
    who_html = profile_link(prof.name, p, links.bot_name(port), admin=prof.admin)
    await show.edit(cb, db, terms.slot_full(who_html, int(got[1].used), int(got[1].limit)), kb.slot_kb(n, p))
    await cb.answer()


async def _move(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock, port: Any,
                data: dict[str, Any], n: int, p: int, *, slot: bool) -> None:
    try:
        async with dialog.acting(state, KIND, n) as opened:
            await link.of(devices_api.Api, "devices").move(n, p, slot)
    except RemoteError as e:
        if errors.why(e) == NO_SEAT and not slot:
            await _slot(cb, db, link, port, n, p)
            return
        unsure = errors.unsure(e)
        if unsure is None:
            await read.refused(cb, e, REFUSED)
            return
        # перенос мог пройти (и со слотом — поднять предел): повтор из того же диалога добавил бы место ещё раз,
        # поэтому диалог закрыт, а карточка прочитана заново — в ней видно, чьё устройство сейчас
        errors.note(e, unsure)
        await state.clear()
        await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n, port), data, note=errors.line(unsure),
                                state=state, who=who, link=link, clock=clock)
        return
    await state.clear()
    to = dict(opened.get(TO) or {}).get(str(p), "")
    note = words.moved(str(opened.get(TITLE) or ""), str(opened.get(FROM) or ""), str(to))
    await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n, port), data, toast=words.MOVED, note=note,
                            state=state, who=who, link=link, clock=clock)


async def on_go(cb: CallbackQuery, callback_data: ReassignCB, state: FSMContext, who: Who, db: Db, link: Link,
                clock: Clock, port: Any = None, **data: Any) -> None:
    """Профиль выбран: перенос; мест нет — вопрос про слот."""
    await _move(cb, state, who, db, link, clock, port, data, callback_data.device_id, callback_data.client_id,
                slot=False)


async def on_slot(cb: CallbackQuery, callback_data: ReassignCB, state: FSMContext, who: Who, db: Db, link: Link,
                  clock: Clock, port: Any = None, **data: Any) -> None:
    """«➕ Слот и перенести»: перенос с местом одним действием."""
    await _move(cb, state, who, db, link, clock, port, data, callback_data.device_id, callback_data.client_id,
                slot=True)


def make_router() -> Router:
    router = Router(name="admin.devices.transfer")
    router.callback_query(DeviceCB.filter(F.action == "reassign"))(on_ask)
    router.callback_query(ReassignCB.filter(F.stage == "go"))(on_go)
    router.callback_query(ReassignCB.filter(F.stage == "slot_yes"))(on_slot)
    return router


__all__ = ["make_router"]
