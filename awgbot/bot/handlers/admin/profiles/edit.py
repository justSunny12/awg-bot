"""edit.py — правка условий профиля администратором, слоями над карточкой: «✏️ Имя», лимит устройств и лимит трафика
(пресеты и своё число) с тумблером «уведомить».

Пресет действует сразу: карточка с новым значением и всплывашка «было → стало»; прежнее значение слой помнит с открытия —
между нажатием и действием агента не читают. Слой — диалог (`bot/dialog.py`): тумблер и пресеты закрытого или чужого
слоя — устаревшие, двойное касание пишет один раз, отказ записи оставляет слой живым. Ввод берёт диалог так же: второе
сообщение, пришедшее вместе с первым, уходит мимо. Имя и лимит — перезаписи, повтор безвреден: ввод после любого отказа
жив. Число и имя вне границ договора агенту не уходят — тот же слой с причиной. Профиля не стало — причина на главной.

Чего бот не решает: кому и что сказать о правке — агент по аргументу `notify` (на каждом новом слое — снова «уведомить»).
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, PresetCB
from awgbot.bot.handlers.admin.profiles import common, notify
from awgbot.bot.inputs import DEVICES_MAX, GB, NAME_MAX, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.keyboards.profiles import edit as kb
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.profiles import card
from awgbot.bot.states import EditLimit, EditName, EditTrafficLimit
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render import chat as chat_words
from awgbot.render.clock import Clock
from awgbot.render.profiles import edit as words
from awgbot.render.profiles import terms

NAME: Final = "cli_name"                           # вид диалога ввода имени
WAS: Final = "was"                                 # значение до правки: имя, лимит устройств, лимит трафика в байтах


# ── имя ──────────────────────────────────────────────────────────────────────

async def on_name(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    await state.clear()
    await state.set_state(EditName.value)
    await dialog.opened(state, NAME, s.id)
    await show.ask_over(cb, db, state, words.name(s.p.name), CARD, s.id, data,
                        card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)), **{WAS: s.p.name})
    await cb.answer()


async def on_name_input(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    """Новое имя видно на карточке само — в пути и в шапке."""
    n = await common.asked(state)
    memo = await dialog.alive(state, NAME, n)
    ctx = dict(ctx, link=link)
    await show.keep_input(db, message)
    name = (message.text or "").strip()
    why = chat_words.NAME_EMPTY if not name else chat_words.name_long(NAME_MAX) if len(name) > NAME_MAX else ""
    if why:
        await show.back_to_context(message, db, memo, fail=why, again=words.name(str(memo.get(WAS) or "")), state=state, **ctx)
        return
    try:
        async with dialog.acting(state, NAME, n):
            await link.of(users_api.Api, "users").name_put(n, name)
    except RemoteError as e:
        await common.lost(message, db, state, e, ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, memo, state=state, **ctx)


# ── лимиты ───────────────────────────────────────────────────────────────────

def _now(kind: str, s: card.Seen) -> int:
    return int(s.p.device_limit) if kind == kb.DEVICES else int(s.usage.limit)


def _pick(kind: str, s: card.Seen, *, on: bool) -> tuple[str, str]:
    """Слой выбора: что сейчас и ряды."""
    said = words.devices_pick(_now(kind, s), int(s.seat.used)) if kind == kb.DEVICES else words.traffic_pick(_now(kind, s))
    return said, kb.rows(kind, s.id, notify=on)


def _number(kind: str, now: int) -> tuple[str, ...]:
    return words.devices_number(now) if kind == kb.DEVICES else words.traffic_number(now)


async def _put(link: Link, kind: str, n: int, value: int, on: bool) -> None:
    """`value` — мест или байт."""
    if kind == kb.DEVICES:
        await link.of(users_api.Api, "users").limit_put(n, value, on)
    else:
        await link.of(traffic_api.Api, "traffic").limit_profile_put(n, Bytes(value), on)


ACTIONS: Final = {"edit_limit": kb.DEVICES, "edit_traffic": kb.TRAFFIC}
TOGGLES: Final = {kb.toggle(kind): kind for kind in ACTIONS.values()}
ROW: Final = {kb.DEVICES: terms.SEATS, kb.TRAFFIC: terms.TRAFFIC}       # строка карточки с новым значением


async def on_limit(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                   **data: Any) -> None:
    """«лимит» у строки карточки."""
    kind = ACTIONS[callback_data.action]
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    await state.clear()
    await notify.reset_notify(state)
    await state.update_data({WAS: _now(kind, s)})
    await dialog.opened(state, kind, s.id)
    await show.over(cb, db, CARD, s.id, _pick(kind, s, on=True), data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def on_toggle(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    kind = TOGGLES[callback_data.action]
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    on = await notify.flipped(state, kind, s.id)
    await show.over(cb, db, CARD, s.id, _pick(kind, s, on=on), data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def _other(cb: CallbackQuery, kind: str, n: int, state: FSMContext, db: Db, link: Link, clock: Clock,
                 data: dict[str, Any]) -> None:
    """«✏️ Другое»: ввод числа на месте выбора; тумблер остаётся, каким был."""
    s = await card.pressed(cb, n, state, db, link, clock, data)
    if s is None:
        return
    await dialog.alive(state, kind, n)
    await state.set_state(EditLimit.value if kind == kb.DEVICES else EditTrafficLimit.value)
    now = _now(kind, s)
    await show.ask_over(cb, db, state, _number(kind, now), CARD, n, data,
                        card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)), **{WAS: now})
    await cb.answer()


async def on_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    kind, n, val = callback_data.kind, callback_data.ref, callback_data.val
    if val < 0:
        await _other(cb, kind, n, state, db, link, clock, data)
        return
    new = val if kind == kb.DEVICES else val * GB
    try:
        async with dialog.acting(state, kind, n) as opened:
            await _put(link, kind, n, new, notify.of(opened))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    was = int(opened.get(WAS) or 0)
    said = words.devices_toast(was, new) if kind == kb.DEVICES else words.traffic_toast(was, new)
    await outcome.done_here(cb, db, (CARD, n), data, toast=said, mark=ROW[kind], trace=said, state=state, link=link,
                            clock=clock)


async def _typed(message: Message, kind: str, state: FSMContext, db: Db, link: Link, ctx: dict[str, Any]) -> None:
    n = await common.asked(state)
    memo = await dialog.alive(state, kind, n)
    ctx = dict(ctx, link=link)
    await show.keep_input(db, message)
    devices = kind == kb.DEVICES
    value = parse_uint((message.text or "").strip(), 0, DEVICES_MAX if devices else TRAFFIC_GB_MAX)
    if value is None:
        await show.back_to_context(message, db, memo, fail=terms.BAD_DEVICES if devices else terms.BAD_TRAFFIC,
                                   again=_number(kind, int(memo.get(WAS) or 0)), state=state, **ctx)
        return
    try:
        async with dialog.acting(state, kind, n) as opened:
            await _put(link, kind, n, value if devices else value * GB, notify.of(opened))
    except RemoteError as e:
        await common.lost(message, db, state, e, ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, memo, mark=ROW[kind], state=state, **ctx)


async def on_devices_input(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    await _typed(message, kb.DEVICES, state, db, link, ctx)


async def on_traffic_input(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    """Тот же шаг диалога бывает у предела устройства: чужой диалог уходит дальше."""
    await _typed(message, kb.TRAFFIC, state, db, link, ctx)


def make_router() -> Router:
    router = Router(name="admin.profiles.edit")
    router.callback_query(ClientCB.filter(F.action == "edit_name"))(on_name)
    router.callback_query(ClientCB.filter(F.action.in_(frozenset(ACTIONS))))(on_limit)
    router.callback_query(ClientCB.filter(F.action.in_(frozenset(TOGGLES))))(on_toggle)
    router.callback_query(PresetCB.filter(F.kind.in_(frozenset(ROW))))(on_preset)
    router.message(EditName.value)(on_name_input)
    router.message(EditLimit.value)(on_devices_input)
    router.message(EditTrafficLimit.value)(on_traffic_input)
    return router


__all__ = ["make_router"]
