"""provision.py — «🚀 Развернуть»: развёртывание доступа через шлюзы на сервере.

Нажатие отвечено сразу, под меню — сообщение хода; исход развёртывания приходит событием и правит это сообщение
(`bot/live.py`, ключ события `provision`): строка, пришедшая раньше ответа, ложится туда же — ожидание ставится до вызова.
После ответа меню перечитывается списком шлюзов: принятое развёртывание снимает кнопку и говорит «разворачиваю» — если
человек за это время ничего не нажал и не написал, иначе список лёг бы на экран, который тот уже открыл.

Отказ — словами в том же сообщении: развёртывание уже идёт, служба хоста отказала или молчит. Ответа не дождались —
исход неизвестен, ожидание не снимается: задание могло быть принято, и его исход ляжет в то же сообщение. Второе касание,
пока первое ещё идёт, второго сообщения не заводит — окно «уже разворачивается». Второму администратору, а после
перезапуска бота и первому, исход приходит уведомлением: ждать его в памяти некому.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Final, Mapping

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.routing import api as routing_api
from awgbot.bot import dialog, errors, live, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.common import hide_only
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.store import Db
from awgbot.bot.tg import answers
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg import send as tg
from awgbot.proto.errors import RemoteError
from awgbot.render.gateways import provision as words
from awgbot.render.textfmt.atoms import fail, toast_cap

KEY: Final = "provision"                   # ключ живого сообщения события `evt_regionalRouting_provision`
_JOB: Final = "routeprov"                  # вид задания развёртывания в отказе `busy{why: job, kind}`


def _refused(e: RemoteError) -> str:
    """Отказ строкой сообщения: развёртывание уже идёт — своими словами, прочее — общими."""
    if e.name == "busy" and e.data.get("why") == "job" and e.data.get("kind") == _JOB:
        return fail(words.BUSY)
    kind = errors.unsure(e) or errors.kind_of(e)
    errors.note(e, kind)
    return errors.line(kind)


def _now(ctx: Mapping[str, Any]) -> str:
    clock = ctx.get("clock")
    return (clock.now if clock is not None else datetime.now(timezone.utc)).isoformat()


async def _provision(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, ctx: dict[str, Any]) -> None:
    bot, place, _ = show.origin(cb)
    await cb.answer()
    pace = tg_pace.of(bot)
    # «Скрыть» — сразу: после перезапуска бота посреди хода исход придёт уведомлением, а ход остался бы в чате навсегда
    mid = (await tg.send(bot, place, words.GOING, hide_only(), silent=False, pace=pace)).message
    if mid is not None:
        live.expect(db, place.chat, mid, KEY)
    try:
        await link.of(routing_api.Api, "routing").provision()
    except RemoteError as e:
        if errors.unsure(e) is None and not live.cancel(db, place.chat, KEY):
            mid = None                                    # в него лёг исход развёртывания, начатого другим администратором
        text = _refused(e)
        if mid is None or not (await tg.edit(bot, place.chat, mid, text, hide_only(), pace=pace)).done:
            await tg.persist(bot, place, text, hide_only(), pace=pace)
    else:
        if mid is not None:
            await live.bind(db, KEY, place.chat, mid, at=_now(ctx))
    if answers.latest(cb):
        await state.clear()
        await outcome.done_here(cb, db, common.LIST, ctx, state=state)


async def on_provision(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            await _provision(cb, state, db, link, dict(data, link=link))
    except dialog.Taken:
        await cb.answer(toast_cap(words.BUSY), show_alert=True)


def make_router() -> Router:
    router = Router(name="admin.gateways.provision")
    router.callback_query(SetCB.filter((F.sec == kb.ROOT) & (F.act == "do") & (F.key == kb.PROVISION)))(on_provision)
    return router


__all__ = ["KEY", "make_router"]
