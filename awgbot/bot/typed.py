"""typed.py — ввод значения слоем: приглашение на экране-хозяине, разбор, запись и её исход. Способ один на все поля, что бы
они ни меняли, — ключ настройки (`bot/settings/section.py`) или слот шлюза (`bot/gateways/entry.py`); раздел решает, что
прочитать для приглашения и как найти поле.

Приглашение помнит диалог, и переспрос показывает его без второго чтения. Введённое не годится или запись отказана
словами — ввод жив, причина над подсказкой; из списка принято не всё — принятое подсвечено на экране, не принятое названо,
хвост — дверью в список. Исход неизвестен — ввод закрыт, и это сказано: запись могла и пройти, повтор добавил бы уже
добавленное. Иной отказ говорит вход, ввод жив. Второе сообщение, пришедшее вместе с первым, уходит мимо: диалог уже взят
(`bot/dialog.py`).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Final, Protocol

from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State
from aiogram.types import CallbackQuery, Message

from awgbot.bot import dialog, errors, links, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.lists import snapshot
from awgbot.bot.place import Place
from awgbot.bot.settings import section
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.gateways import terms as words
from awgbot.render.textfmt import rich

VALUE: Final = "value"                   # вид диалога ввода; объект — тот, чьё поле (слот; у раздела настроек — 0)
FIELD: Final = "value_field"             # какое поле вводят — именем, по которому его найдёт раздел
ASK: Final = "value_ask"                 # блоки приглашения — переспросу
DOOR: Final = "value_door"               # нажатие, которое открывает хозяина: выход из списка не принятого


class Field(Protocol):
    """Что приёму нужно от поля; значения — у объявлений разделов (`section.Field`, `entry.Entry`)."""
    @property
    def row(self) -> str: ...
    @property
    def parse(self) -> Callable[[str], Any]: ...
    @property
    def put(self) -> Callable[[Link, int, Any], Awaitable[section.Marks]]: ...
    @property
    def refused(self) -> section.Refused: ...
    @property
    def hide(self) -> str: ...


async def ask(cb: CallbackQuery, db: Db, state: FSMContext, step: State, field: Field, name: Any, target: tuple[str, int],
              prompt: section.Blocks, data: Mapping[str, Any], host: screens.Parts | None = None, *, door: str) -> None:
    """Приглашение `prompt` слоем на экране `target`; прежний диалог закрыт. `name` — чем поле найти, когда введут;
    `data`, `host` — как у `show.ask_over`."""
    await state.clear()
    await state.set_state(step)
    await dialog.opened(state, VALUE, target[1])
    await show.ask_over(cb, db, state, prompt, *target, data, host, ctx_hide=field.hide,
                        **{FIELD: name, ASK: prompt, DOOR: door})
    await cb.answer()


async def held(state: FSMContext) -> dict[str, Any]:
    """Данные открытого ввода; ввод уже взят или закрыт — сообщение уходит мимо."""
    return await dialog.alive(state, VALUE, int((await state.get_data()).get("ctx_ref") or 0))


async def _more(db: Db, place: Place, ctx: Mapping[str, Any], bad: section.Partly, door: str) -> str:
    """Дверь в список всего не принятого, когда поимённо оно не помещается; список не записался — пусто."""
    clock = ctx["clock"]
    key = await db.run(snapshot.keep_rows, links.bot_name(ctx.get("port")), place.chat, bad.title, bad.rows, door, words.SHOWN,
                       now=clock.now, tz=clock.tz)
    return rich.go(key, words.rest(len(bad.rows))) if key else ""


async def accept(message: Message, db: Db, state: FSMContext, field: Field, memo: Mapping[str, Any], ctx: dict[str, Any], *,
                 after: section.After | None = None,
                 lost: Callable[[RemoteError], Awaitable[bool]] | None = None,
                 then: Callable[[Any], Awaitable[None]] | None = None) -> None:
    """Введённое — в запись, исход — на хозяина. `memo` — от `held`, `ctx` — данные обновления с `link` и `clock`; `after` —
    что сменилось для показа вместе с записью; `lost` — объекта больше нет: сказано им самим — `True`; `then` — следующий шаг по принятому значению вместо
    возврата на хозяина."""
    ref = int(memo["ctx_ref"])
    await show.keep_input(db, message)

    async def again(bad: section.Bad) -> None:
        blocks: tuple[str, ...] = () if isinstance(bad, section.Shut) else memo[ASK]
        marks: section.Marks = None
        if isinstance(bad, section.Partly):
            blocks = (words.rejected(bad.rows, await _more(db, Place.of(message), ctx, bad, memo[DOOR])), *blocks)
            marks = bad.marks
        await show.back_to_context(message, db, memo, fail=str(bad), again=blocks, mark=marks or "", state=state, **ctx)
    try:
        got = field.parse((message.text or "").strip())
    except section.Bad as bad:
        await again(bad)
        return
    try:
        async with dialog.acting(state, VALUE, ref):
            marks = await field.put(ctx["link"], ref, got)
    except section.Bad as bad:
        await again(bad)
        return
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            await again(section.Shut(errors.said(unsure)))
            return
        if lost is not None and await lost(e):
            return
        said = section.refusal(e, field.refused)
        if said is None:
            raise
        await again(section.Bad(said))
        return
    if after is not None:
        ctx.update(await after(dict(ctx, db=db)))
    await state.clear()
    if then is not None:
        await then(got)
        return
    await show.back_to_context(message, db, memo, mark=marks or field.row, state=state, **ctx)


__all__ = ["FIELD", "Field", "accept", "ask", "held"]
