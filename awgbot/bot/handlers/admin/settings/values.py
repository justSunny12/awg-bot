"""values.py — обработчики, общие разделам настроек: открыть раздел, переключить тумблер, ввести значение слоем.

Тумблер действует сразу: пишется положение, которое несёт кнопка, раздел перечитан, исход — всплывашкой, а опоздавший —
подсветкой строки. Кнопка без положения (прежних выпусков) и незнакомый ключ — устаревшие.

Ввод: приглашение со значением, которое стоит сейчас, — слой на разделе; слова приглашения помнит диалог, и переспрос
показывает их без второго чтения. Введённое не годится или запись отказана словами — ввод жив, причина над подсказкой;
иной отказ говорит вход, ввод тоже жив: запись — перезапись, повтор безвреден. Второе сообщение, пришедшее вместе с
первым, уходит мимо: диалог уже взят (`bot/dialog.py`).
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.settings import section
from awgbot.bot.settings import values as stored
from awgbot.bot.states import SettingsInput
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import toggle as words
from awgbot.render.textfmt.atoms import Toast

VALUE: Final = "setting"                 # вид диалога ввода
FIELD: Final = "setting_field"           # какое поле вводят: (раздел, ключ)
ASK: Final = "setting_ask"               # блоки приглашения — переспросу
WANTED: Final = {kb.ON: True, kb.OFF: False}


async def on_open(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, gateways: bool = False,
                  **_: Any) -> None:
    s = section.of(callback_data.sec)
    shown = s.parts(await s.seen(link), gateways)
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


async def on_toggle(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    s = section.of(callback_data.sec)
    t, on = section.toggle(s.sec, callback_data.key), WANTED.get(callback_data.val)
    if t is None or on is None:
        await errors.tell(cb, Toast.stale)
        return
    try:
        await stored.put(link, t.setting, "true" if on else "false")
    except RemoteError as e:
        ask = t.asks.get(errors.why(e) or "")
        if ask is not None:
            await state.clear()
            await show.over(cb, db, s.kind, 0, ask(), data, link=link, state=state)
            await cb.answer()
            return
        said = section.refusal(e, {})
        if said is None:
            raise
        await errors.tell(cb, said)
        return
    await state.clear()
    toast = words.said(t.said or t.row, on)
    await outcome.done_here(cb, db, (s.kind, 0), data, toast=toast, mark=t.row, trace=toast, state=state, link=link)


async def on_edit(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, gateways: bool = False,
                  **data: Any) -> None:
    s = section.of(callback_data.sec)
    f = section.entry(s.sec, callback_data.key)
    if f is None:
        await errors.tell(cb, Toast.stale)
        return
    seen = await s.seen(link)
    prompt = f.ask(seen)
    await state.clear()
    await state.set_state(SettingsInput.value)
    await dialog.opened(state, VALUE)
    await show.ask_over(cb, db, state, prompt, s.kind, 0, data, s.parts(seen, gateways),
                        **{FIELD: (s.sec, f.setting.key), ASK: prompt})
    await cb.answer()


async def on_input(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    memo = await dialog.alive(state, VALUE)
    f = section.entry(*memo[FIELD])
    assert f is not None                                   # поле взято из перечня при открытии ввода
    ctx = dict(ctx, link=link)
    await show.keep_input(db, message)

    async def again(why: str) -> None:
        await show.back_to_context(message, db, memo, fail=why, again=memo[ASK], state=state, **ctx)
    try:
        got = f.parse((message.text or "").strip())
    except section.Bad as bad:
        await again(str(bad))
        return
    try:
        async with dialog.acting(state, VALUE):
            await f.put(link, got)
    except RemoteError as e:
        said = section.refusal(e, f.refused)
        if said is None:
            raise
        await again(said)
        return
    await state.clear()
    await show.back_to_context(message, db, memo, mark=f.row, state=state, **ctx)


def make_router() -> Router:
    router = Router(name="admin.settings.values")
    mine = F.sec.in_(section.known())
    router.callback_query(SetCB.filter(mine & (F.act == "open")))(on_open)
    router.callback_query(SetCB.filter(mine & (F.act == "toggle")))(on_toggle)
    router.callback_query(SetCB.filter(mine & (F.act == "edit")))(on_edit)
    router.message(SettingsInput.value)(on_input)
    return router


__all__ = ["make_router"]
