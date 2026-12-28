"""delete.py — удаление профиля у администратора: вопрос слоем над карточкой и само удаление.

Вопрос называет, сколько устройств уйдёт вместе с профилем и кто из держателей потеряет переданное. Можно ли удалить —
решает агент, бот лишь переводит отказ в слова. Удаление не одной транзакцией: устройство, которое AWG не снял, остаётся, и
с ним — профиль (`done` нет); тогда отказ — окном на карточке, прочитанной заново: что осталось, видно на ней. Удалён —
список профилей и всплывашка. Держателям снятых устройств говорит агент — и при частичном удалении.

Вопрос — диалог (`bot/dialog.py`): «🗑 Удалить» действует, только пока он открыт, и берёт его до вызова агента — двойное
касание удаляет один раз. Отказ оставляет слой живым.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.people import api as people_api
from awgbot.agent.people.model import Removed
from awgbot.agent.users.model import SERVICE
from awgbot.bot import dialog, errors, outcome, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common, listing
from awgbot.bot.keyboards.profiles import delete as kb
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.profiles import card
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.profiles import delete as words
from awgbot.render.textfmt.atoms import toast_cap

FAILS: Final = {**common.GONE, SERVICE: words.ADMIN_UNDELETABLE}
DELETE: Final = "delete"            # вид диалога вопроса


async def on_delete(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    await state.clear()
    await state.update_data({common.NAME: s.p.name})
    await dialog.opened(state, DELETE, s.id)
    question = words.ask(s.p.name, len(s.devices), [(reads.person(x.holder), x.device.name) for x in s.lent])
    await show.over(cb, db, CARD, s.id, (question, kb.answers(s.id)), data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def on_delete_yes(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                        **data: Any) -> None:
    n = callback_data.client_id
    try:
        async with dialog.acting(state, DELETE, n) as opened:
            removed: Removed = await link.of(people_api.Api, "people").remove(n)
    except RemoteError as e:
        await errors.refused(cb, e, FAILS)
        return
    await state.clear()
    name = str(opened.get(common.NAME) or "")
    ctx: dict[str, Any] = dict(state=state, link=link, clock=clock)
    if not removed.done:
        await outcome.done_here(cb, db, (CARD, n), data, fail=words.kept(name, [k.name for k in removed.kept]), **ctx)
        return
    place = show.origin(cb)[1]
    said = toast_cap(words.deleted_toast(name, len(removed.gone)))
    await outcome.done_here(cb, db, lambda: listing.parts(link, place, gateways=gateways_of(data)), data, toast=said, **ctx)


def make_router() -> Router:
    router = Router(name="admin.profiles.delete")
    router.callback_query(ClientCB.filter(F.action == "delete"))(on_delete)
    router.callback_query(ClientCB.filter(F.action == "delete_yes"))(on_delete_yes)
    return router


__all__ = ["make_router"]
