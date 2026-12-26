"""values.py — обработчики, общие разделам настроек: открыть раздел, переключить тумблер, выбрать из готового, ввести
значение слоем.

Тумблер действует сразу: пишется положение, которое несёт кнопка, раздел перечитан, исход — всплывашкой, а опоздавший —
подсветкой строки. Кнопка без положения (прежних выпусков) и незнакомый ключ — устаревшие.

Выбор — так же: кнопка несёт слово, которое запишет; без слова она открывает слой выбора. Прежнее значение читается перед
записью: всплывашка называет «было → стало».

Ввод: приглашение со значением, которое стоит сейчас, — слой на разделе; слова приглашения помнит диалог, и переспрос
показывает их без второго чтения. Введённое не годится или запись отказана словами — ввод жив, причина над подсказкой;
иной отказ говорит вход, ввод тоже жив: запись — перезапись, повтор безвреден. Второе сообщение, пришедшее вместе с
первым, уходит мимо: диалог уже взят (`bot/dialog.py`).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.middleware import arrows_of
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
                  **data: Any) -> None:
    s = section.of(callback_data.sec)
    shown = section.draw(s, await s.seen(link), gateways, data.get("clock"), show.origin(cb)[1], arrows_of(data))
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


async def _refused(cb: CallbackQuery, e: RemoteError, s: section.Section, asks: Mapping[str, Callable[[], section.Blocks]],
                   words_: section.Refused, state: FSMContext, db: Db, link: Link, data: dict[str, Any]) -> None:
    """Отказ записи по нажатию: вопрос слоем, слова окном; ни того, ни другого — отказ уходит входу."""
    ask = asks.get(errors.why(e) or "")
    if ask is not None:
        await state.clear()
        await show.over(cb, db, s.kind, 0, ask(), data, link=link, state=state)
        await cb.answer()
        return
    said = section.refusal(e, words_)
    if said is None:
        raise e
    await errors.tell(cb, said)


async def on_toggle(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    s = section.of(callback_data.sec)
    t, on = section.toggle(s.sec, callback_data.key), WANTED.get(callback_data.val)
    if t is None or on is None:
        await errors.tell(cb, Toast.stale)
        return
    said: str | None = None
    try:
        if t.put is not None:
            said = await t.put(link, on)
        else:
            await stored.put(link, t.setting, "true" if on else "false")
    except RemoteError as e:
        await _refused(cb, e, s, t.asks, t.refused, state, db, link, data)
        return
    await state.clear()
    toast = said or words.said(t.said or t.row, on)
    await outcome.done_here(cb, db, (s.kind, 0), data, toast=toast, alert=bool(said), mark=t.row, trace=toast, state=state,
                            link=link)


async def on_pick(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, gateways: bool = False,
                  **data: Any) -> None:
    s, word = section.of(callback_data.sec), callback_data.val
    p = section.pick(s.sec, callback_data.key)
    if p is None or (p.layer is None if not word else word not in p.words):
        await errors.tell(cb, Toast.stale)
        return
    if not word:
        assert p.layer is not None
        seen = await s.seen(link)
        await state.clear()
        host = section.draw(s, seen, gateways, data.get("clock"), show.origin(cb)[1], arrows_of(data))
        await show.over(cb, db, s.kind, 0, section.layer(s, p, seen, data.get("clock")), data, host, link=link, state=state)
        await cb.answer()
        return
    before = str((await stored.read(link, p.setting)).text(p.setting))
    data = dict(data, gateways=gateways)
    try:
        await stored.put(link, p.setting, "" if word == kb.NONE else word)
    except RemoteError as e:
        await _refused(cb, e, s, p.asks, p.refused, state, db, link, data)
        return
    if p.after is not None:
        data.update(await p.after(dict(data, db=db, link=link)))
    await state.clear()
    toast = p.said(before, word)
    await outcome.done_here(cb, db, (s.kind, 0), data, toast=toast, mark=p.row, trace=toast, state=state, link=link)


async def on_edit(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, gateways: bool = False,
                  **data: Any) -> None:
    s = section.of(callback_data.sec)
    f = section.entry(s.sec, callback_data.key)
    if f is None:
        await errors.tell(cb, Toast.stale)
        return
    seen = await s.seen(link)
    prompt = section.prompt(s, f, seen, data.get("clock"))
    await state.clear()
    await state.set_state(SettingsInput.value)
    await dialog.opened(state, VALUE)
    host = section.draw(s, seen, gateways, data.get("clock"), show.origin(cb)[1], arrows_of(data))
    await show.ask_over(cb, db, state, prompt, s.kind, 0, data, host, **{FIELD: (s.sec, f.setting.key), ASK: prompt})
    await cb.answer()


async def on_input(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    memo = await dialog.alive(state, VALUE)
    f = section.entry(*memo[FIELD])
    assert f is not None                                   # поле взято из перечня при открытии ввода
    ctx = dict(ctx, link=link)
    await show.keep_input(db, message)

    async def again(why: str, *, shut: bool = False) -> None:
        await show.back_to_context(message, db, memo, fail=why, again=() if shut else memo[ASK], state=state, **ctx)
    try:
        got = f.parse((message.text or "").strip())
    except section.Bad as bad:
        await again(str(bad))
        return
    try:
        async with dialog.acting(state, VALUE):
            marks = await f.put(link, got)
    except section.Bad as bad:
        await again(str(bad), shut=isinstance(bad, section.Shut))
        return
    except RemoteError as e:
        said = section.refusal(e, f.refused)
        if said is None:
            raise
        await again(said)
        return
    if f.after is not None:
        ctx.update(await f.after(dict(ctx, db=db)))
    await state.clear()
    await show.back_to_context(message, db, memo, mark=marks or f.row, state=state, **ctx)


def make_router() -> Router:
    router = Router(name="admin.settings.values")
    mine = F.sec.in_(section.known())
    router.callback_query(SetCB.filter(F.sec.in_(section.plain()) & (F.act == "open")))(on_open)
    router.callback_query(SetCB.filter(mine & (F.act == "toggle")))(on_toggle)
    router.callback_query(SetCB.filter(mine & (F.act == "edit")))(on_edit)
    router.callback_query(SetCB.filter(mine & (F.act == "pick")))(on_pick)
    router.message(SettingsInput.value)(on_input)
    return router


__all__ = ["make_router"]
