"""block.py — «🔒 Заблокировать устройство?» пользователя и гостя: подтверждение и блокировка своей кнопкой.

Подтверждение открывает диалог (метка — вид и номер устройства): «🔒 Заблокировать» исполняется только из него —
кнопка прежнего сообщения, двойное нажатие и подтверждение после перезапуска уходят обработчику устаревшей кнопки.
Блокировка — перезапись: отказ оставляет диалог живым, повтор безвреден. После удачи — карточка на месте и
всплывашка; уведомление второй стороне выпускает агент.

Своё переданное другу владелец не блокирует — им управляет держатель: на кнопку прежней карточки — те же слова, что
«устройства нет», как прежде.
"""
from __future__ import annotations

from html import escape
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices.model import NO_DEVICE
from awgbot.bot import dialog, errors, outcome, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers.client.devices import card, common
from awgbot.bot.keyboards.devices import block as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import block as words
from awgbot.render.devices import terms

KIND: Final = "dev_block"           # вид диалога подтверждения


async def on_ask(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                 clock: Clock, **data: Any) -> None:
    """Вопрос слоем над карточкой; у устройства от друга — что владелец узнает."""
    n = callback_data.ref
    try:
        s = await common.seen(link, who, n)
    except RemoteError as e:
        await read.refused(cb, e, common.GONE)
        return
    if s.whose == "lent":
        await errors.tell(cb, common.GONE[NO_DEVICE])
        return
    await state.clear()
    await dialog.opened(state, KIND, n)
    owner = reads.person(s.parties.owner) if s.whose == "held" else None
    await show.over(cb, db, common.CARD, n, (words.ask(issue.title(s.device), owner), kb.answers(n, common.cancel(n))), data,
                    host=await card.parts(link, clock, who, n, s))
    await cb.answer()


async def on_block(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                   clock: Clock, **data: Any) -> None:
    """«🔒 Заблокировать» из открытого подтверждения: своя блокировка, карточка на месте и всплывашка."""
    n = callback_data.ref
    try:
        async with dialog.acting(state, KIND, n):
            await link.of(blocks_api.Api, "blocks").device_block(n, common.OWN_BLOCK)
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)
        return
    await state.clear()
    await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n), data, toast=words.BLOCKED, mark=terms.CLOSED,
                            trace=escape(words.BLOCKED, quote=False), state=state, who=who, link=link,
                            clock=clock)


def make_router() -> Router:
    router = Router(name="client.devices.block")
    router.callback_query(BlockCB.filter((F.target == "dev") & (F.action == "menu_block")))(on_ask)
    router.callback_query(BlockCB.filter((F.target == "dev") & (F.action == "block")))(on_block)
    return router


__all__ = ["make_router"]
