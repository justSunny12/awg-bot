"""values.py — обработчики, общие разделам настроек: открыть раздел, переключить тумблер, выбрать из готового, ввести
значение слоем.

Тумблер действует сразу: пишется положение, которое несёт кнопка, раздел перечитан, исход — всплывашкой, а опоздавший —
подсветкой строки. Кнопка без положения (прежних выпусков) и незнакомый ключ — устаревшие.

Выбор — так же: кнопка несёт слово, которое запишет; без слова она открывает слой выбора. Прежнее значение читается перед
записью: всплывашка называет «было → стало».

Ввод: приглашение со значением, которое стоит сейчас, — слой на разделе; как он принимает введённое и чем кончается —
`bot/typed.py`.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import errors, outcome, show, typed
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
    t, on = section.toggle(s.sec, callback_data.key), kb.WANTED.get(callback_data.val)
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
    host = section.draw(s, seen, gateways, data.get("clock"), show.origin(cb)[1], arrows_of(data))
    await typed.ask(cb, db, state, SettingsInput.value, f, (s.sec, f.setting.key), (s.kind, 0),
                    section.prompt(s, f, seen, data.get("clock")), data, host, door=SetCB(sec=s.sec, act="open").pack())


async def on_input(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    memo = await typed.held(state)
    f = section.entry(*memo[typed.FIELD])
    assert f is not None                                   # поле взято из перечня при открытии ввода
    await typed.accept(message, db, state, f, memo, dict(ctx, link=link), after=f.after)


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
