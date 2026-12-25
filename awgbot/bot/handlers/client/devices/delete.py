"""delete.py — «🗑 Удалить устройство?» пользователя и гостя: подтверждение и удаление.

Подтверждение открывает диалог (метка — вид и номер устройства), и он помнит, что сказать после: имя и сколько мест
освободится. «🗑 Удалить» исполняется только из него: кнопка прежнего сообщения (`dd:…:confirm` 4.2.x), двойное
нажатие и подтверждение после перезапуска уходят обработчику устаревшей кнопки. Отказ оставляет диалог живым.

Сколько ещё можно добавить — по местам, прочитанным с подтверждением: между действием и показом бот агента не
читает. Итог — всплывашкой на списке; устройств не осталось (у гостя — и переданных) — на главной. Кому что сказать
(держателю своего переданного, владельцу удалённого держателем) — агент событиями.
"""
from __future__ import annotations

import dataclasses
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Held, Seat
from awgbot.bot import dialog, outcome, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DelDeviceCB
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers.client.devices import card, common, listing
from awgbot.bot.keyboards.devices import delete as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import delete as words

KIND: Final = "dev_delete"          # вид диалога подтверждения
NAME: Final = "name"                # имя удаляемого — итогу
FREE: Final = "free"                # сколько можно будет добавить после; `None` — хвоста нет


def _whose(who: Who, whose: common.Whose, seat: Seat | None, held: list[Held]) -> words.Whose:
    if whose == "held":
        return "held_only" if common.guest(who) and len(held) == 1 else "held"
    if whose == "own" and seat is not None and int(seat.used) == 1:
        return "only"
    return whose


def _free(whose: words.Whose, seat: Seat | None) -> int | None:
    """Мест после удаления своего: при конечном пределе и свободном месте; чужое места не освобождает."""
    if seat is None or whose in ("held", "held_only") or not int(seat.limit):
        return None
    free = int(seat.limit) - int(seat.used) + 1
    return free if free > 0 else None


async def on_ask(cb: CallbackQuery, callback_data: DelDeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 clock: Clock, **data: Any) -> None:
    """Вопрос слоем над карточкой; места своего профиля (у гостя — переданное ему) — той же пачкой."""
    n = callback_data.device_id
    devices = link.of(devices_api.Api, "devices")
    more = ([devices.held.call(int(who.holder or 0))] if common.guest(who)
            else [devices.seats.call(int(who.profile or 0))])
    try:
        s = await common.seen(link, who, n, *more)
    except RemoteError as e:
        await read.refused(cb, e, common.GONE)
        return
    seat: Seat | None = None if common.guest(who) else s.more[0]
    held: list[Held] = s.more[0] if common.guest(who) else []
    whose = _whose(who, s.whose, seat, held)
    parties = s.parties
    other = parties.holder if whose == "lent" else parties.owner if whose in ("held", "held_only") else None
    name = issue.title(s.device)
    await state.clear()
    await dialog.opened(state, KIND, n)
    await state.update_data({NAME: name, FREE: _free(whose, seat)})
    question = words.ask(name, whose, None if other is None else reads.person(other))
    await show.over(cb, db, common.CARD, n, (question, kb.answers(n, common.cancel(n))), data, host=await card.parts(link, clock, who, n, s))
    await cb.answer()


async def on_yes(cb: CallbackQuery, callback_data: DelDeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 clock: Clock, **data: Any) -> None:
    """«🗑 Удалить» из открытого подтверждения: список с итогом, не осталось ничего — главная."""
    n = callback_data.device_id
    try:
        async with dialog.acting(state, KIND, n) as opened:
            await link.of(devices_api.Api, "devices").remove(n)
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)
        return
    await state.clear()
    place = show.origin(cb)[1]
    left = opened.get(FREE)
    name, free = str(opened.get(NAME) or ""), None if left is None else int(left)
    # вход прочитан до удаления: главная гостя по нему читала бы условия владельца, которые ему уже не открыты
    who = dataclasses.replace(who, held=[h for h in who.held if int(h.device) != n])
    await outcome.done_here(cb, db, lambda: listing.parts(link, clock, who, place, keep_empty=False), data,
                            toast=words.removed_toast(name, free), trace=words.removed(name, free),
                            state=state, who=who, link=link, clock=clock)


def make_router() -> Router:
    router = Router(name="client.devices.delete")
    router.callback_query(DelDeviceCB.filter(F.stage == "ask"))(on_ask)
    router.callback_query(DelDeviceCB.filter(F.stage == "confirm"))(on_yes)
    return router


__all__ = ["make_router"]
