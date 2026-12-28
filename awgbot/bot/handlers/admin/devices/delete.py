"""delete.py — «🗑 Удалить устройство?» у администратора, слоем над карточкой, и удаление; кнопка прежней выдачи устройству,
добавленному не ботом (`dd:<n>`), — тот же вопрос.

Вопрос открывает диалог (метка — вид и номер устройства), и он помнит имя и экран, куда вернуться: «🗑 Удалить»
исполняется только из него — кнопка прежнего сообщения (`dd:…:confirm` 4.2.x), двойное нажатие и подтверждение после
перезапуска уходят обработчику устаревшей кнопки. Отказ оставляет диалог живым. «Единственное» — по местам профиля,
прочитанным с вопросом. После удаления — экран, откуда устройство было видно (свои устройства, карточка профиля, без
владельца); его нет — главная. Держателю говорит агент.
"""
from __future__ import annotations

from html import escape
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.bot import dialog, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DelDeviceCB
from awgbot.bot.devices import card, read
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards.devices import delete as kb
from awgbot.bot.keyboards.devices.terms import cancel
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import delete as words
from awgbot.render.textfmt.atoms import is_long, toast_cap

KIND: Final = "adm_dev_delete"      # вид диалога подтверждения
NAME: Final = "name"                # имя удаляемого — итогу
BACK: Final = "back"                # вид реестра и номер экрана после удаления


async def on_ask(cb: CallbackQuery, callback_data: DelDeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 clock: Clock, **data: Any) -> None:
    """Вопрос слоем над карточкой; места профиля-владельца — той же пачкой."""
    n = callback_data.device_id
    try:
        d = await read.device(link, n)
    except RemoteError as e:
        await read.refused(cb, e, read.GONE)
        return
    s = await card.pressed(cb, link, who, n, link.of(devices_api.Api, "devices").seats.call(int(d.profile)))
    if s is None:
        return
    seat: Seat = s.more[0]
    await state.clear()
    await dialog.opened(state, KIND, n)
    await state.update_data({NAME: s.name, BACK: list(common.back(s))})
    only = s.whose != "nobody" and int(seat.used) == 1
    await show.over(cb, db, common.CARD, n, (words.admin_ask(s.name, only=only), kb.answers(n, cancel(n)[1])), data,
                    card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def on_yes(cb: CallbackQuery, callback_data: DelDeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 **data: Any) -> None:
    """«🗑 Удалить» из открытого вопроса: экран, откуда устройство было видно, и всплывашка."""
    n = callback_data.device_id
    try:
        async with dialog.acting(state, KIND, n) as opened:
            await link.of(devices_api.Api, "devices").remove(n)
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)
        return
    await state.clear()
    kind, ref = opened.get(BACK) or (common.MINE, 0)
    said = words.removed_toast(str(opened.get(NAME) or ""), None)
    await outcome.done_here(cb, db, (str(kind), int(ref)), data, toast=toast_cap(said), alert=is_long(said),
                            trace=escape(said, quote=False), state=state, who=who, link=link)


def make_router() -> Router:
    router = Router(name="admin.devices.delete")
    router.callback_query(DelDeviceCB.filter(F.stage == "ask"))(on_ask)
    router.callback_query(DelDeviceCB.filter(F.stage == "confirm"))(on_yes)
    return router


__all__ = ["make_router"]
