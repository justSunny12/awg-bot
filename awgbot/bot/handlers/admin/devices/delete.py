"""delete.py — «🗑 Удалить устройство?» у администратора: подтверждение и удаление; и «🗑 Удалить» в выдаче устройству,
добавленному не ботом (`dd:<n>` — та же первая ступень).

Подтверждение открывает диалог (метка — вид и номер устройства), и он помнит имя и экран, куда вернуться: «🗑
Удалить» исполняется только из него — кнопка прежнего сообщения (`dd:…:confirm` 4.2.x), двойное нажатие и
подтверждение после перезапуска уходят обработчику устаревшей кнопки. Отказ оставляет диалог живым. «Единственное» —
по местам профиля, прочитанным с подтверждением. После удаления — экран, откуда устройство было видно (свои
устройства, карточка профиля, без профиля), с итогом; его нет — главная. Держателю говорит агент.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Parties, Seat
from awgbot.bot import dialog, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DelDeviceCB, DeviceCB
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards.devices import delete as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.devices import delete as words

KIND: Final = "adm_dev_delete"      # вид диалога подтверждения
NAME: Final = "name"                # имя удаляемого — итогу
BACK: Final = "back"                # вид реестра и номер экрана после удаления


async def on_ask(cb: CallbackQuery, callback_data: DelDeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 port: Any = None, **_: Any) -> None:
    """Подтверждение на месте сообщения; места профиля-владельца — той же пачкой."""
    n = callback_data.device_id
    try:
        d0 = await read.device(link, n)
        got = await common.sides(link, n, link.of(devices_api.Api, "devices").seats.call(int(d0.profile)))
    except RemoteError as e:
        await read.refused(cb, e, read.GONE)
        return
    d: Device = got[0]
    parties: Parties = got[1]
    seat: Seat = got[2]
    name = issue.title(d)
    await state.clear()
    await dialog.opened(state, KIND, n)
    await state.update_data({NAME: name, BACK: list(common.back_view(who, d))})
    only = not d.foreign and int(seat.used) == 1
    await show.edit(cb, db, words.admin_ask(name, common.owner_link(port, who, d, parties), only=only),
                    kb.ask_kb(n, DeviceCB(action="open", device_id=n)))
    await cb.answer()


async def on_yes(cb: CallbackQuery, callback_data: DelDeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 **data: Any) -> None:
    """«🗑 Удалить» из открытого подтверждения: экран, откуда устройство было видно, с итогом."""
    n = callback_data.device_id
    try:
        async with dialog.acting(state, KIND, n) as opened:
            await link.of(devices_api.Api, "devices").remove(n)
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)
        return
    await state.clear()
    kind, ref = opened.get(BACK) or (common.MINE, 0)
    name = str(opened.get(NAME) or "")
    await outcome.done_here(cb, db, (str(kind), int(ref)), data, toast=words.removed_toast(name, None), note=words.admin_removed(name),
                            state=state, who=who, link=link)


def make_router() -> Router:
    router = Router(name="admin.devices.delete")
    router.callback_query(DelDeviceCB.filter(F.stage == "ask"))(on_ask)
    router.callback_query(DelDeviceCB.filter(F.stage == "confirm"))(on_yes)
    return router


__all__ = ["make_router"]
