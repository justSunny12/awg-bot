"""create.py — новый профиль у администратора: имя → лимит устройств → лимит трафика → срок слоями над черновиком, затем
карточка заведённого профиля и приглашение под ней.

Черновик, порядок вопросов и память ответов — `bot/profiles/wizard`. Мастер — диалог (`bot/dialog.py`): «изменить» и
числа закрытого мастера — устаревшие, «Отмена» ведёт на экран, откуда начали. Повтор нажатия числа отвечает на тот же
вопрос тем же и показывает тот же следующий. Число можно и прислать, не нажимая «✏️ Другое». Число и имя вне границ
договора агенту не уходят — тот же вопрос вводом с причиной.

Срок закрывает мастер до заведения: второе нажатие, пришедшее, пока первое ждёт агента, второго профиля не заводит и
данных мастера не трогает — они идущего первого (его отказ возвращает мастер целым) или уже другого диалога. Данных
мастера нет (бот перезапускался, кнопка старого мастера) — всплывашка, кнопки нажатого прочь, главная новым
сообщением. Отказ заведения (вида срока нет в настройках) — мастер жив, срок можно выбрать снова; ответа нет — заведён ли
профиль, неизвестно: мастер закрыт, на его месте — список профилей с причиной, заведённый в нём виден.

Заведение и выпуск кода — два действия одной обработки: заведение кода не отдаёт, поэтому повтор доставки нажатия
получает тот же профиль, а не второй. Профиль заведён — мастера больше нет: приглашение уходит в чат первым (код
показывают один раз), на месте мастера — карточка. Код не вышел («уже выдан» на повторе, нет ответа, имя бота не узнать)
— та же карточка с причиной, «🔁 Новое приглашение» на ней выпустит его заново.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.people import api as people_api
from awgbot.agent.subscription.model import KIND
from awgbot.agent.users.model import Profile
from awgbot.bot import dialog, errors, outcome, presses, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu, PeriodCB, PresetCB
from awgbot.bot.handlers.admin.profiles import common, invite, listing
from awgbot.bot.inputs import DEVICES_MAX, GB, NAME_MAX, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.keyboards.profiles import create as kb
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.middleware import gateways_of
from awgbot.bot.profiles import wizard
from awgbot.bot.states import CreateClient
from awgbot.bot.store import Db, nav
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render import chat as chat_words
from awgbot.render.clock import Clock
from awgbot.render.profiles import create as words
from awgbot.render.profiles import kinds as kinds_words
from awgbot.render.profiles import terms
from awgbot.render.textfmt.atoms import toast_cap


# ── вопросы ──────────────────────────────────────────────────────────────────

async def _ask(cb: CallbackQuery, state: FSMContext, db: Db, got: wizard.Got, at: str, data: dict[str, Any]) -> None:
    """Вопрос вводом: имя и «своё число»."""
    await state.set_state(wizard.STATES[at])
    await show.ask_over(cb, db, state, wizard.ask(at), wizard.back(got), 0, data, wizard.host(got))
    await cb.answer()


async def _pick(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, got: wizard.Got, at: str,
                data: dict[str, Any]) -> None:
    layer = await wizard.pick(link, got, at)                # до памяти: отказ чтения оставляет прежний вопрос живым
    await state.update_data({key: got.get(key) for key in wizard.KEYS.values()})
    await state.set_state(wizard.STATES[at])
    await show.over(cb, db, wizard.back(got), 0, layer, data, wizard.host(got))
    await cb.answer()


async def on_start(cb: CallbackQuery, callback_data: Menu, state: FSMContext, db: Db, **data: Any) -> None:
    """«➕ Профиль» главной и списков."""
    await state.clear()
    await dialog.opened(state, kb.CREATE)
    got = {wizard.BACK: kb.HOSTS[callback_data.action]}
    await state.update_data(got)
    await _ask(cb, state, db, got, kb.NAME, data)


async def on_change(cb: CallbackQuery, callback_data: Menu, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """«изменить» у ответа."""
    got = await dialog.alive(state, kb.CREATE)
    if callback_data.action == kb.NAME:
        await _ask(cb, state, db, got, kb.NAME, data)
    else:
        await _pick(cb, state, db, link, got, callback_data.action, data)


async def on_number(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    got = await dialog.alive(state, kb.CREATE)
    at = callback_data.kind
    if callback_data.val < 0:
        await _ask(cb, state, db, got, at, data)
        return
    got = {**got, wizard.KEYS[at]: int(callback_data.val)}
    await _pick(cb, state, db, link, got, wizard.step(got), data)


async def _typed(message: Message, at: str, state: FSMContext, db: Db, link: Link, value: str | int | None, why: str,
                 data: dict[str, Any]) -> None:
    """Ответ `value` текстом; не годится — `why`."""
    got = await dialog.alive(state, kb.CREATE)
    await show.keep_input(db, message)
    if value is None:
        await show.back_to_context(message, db, {"ctx_kind": wizard.back(got)}, fail=why, again=wizard.ask(at), state=state,
                                   host=wizard.host(got), link=link, **data)
        return
    got = {**got, wizard.KEYS[at]: value}
    to = wizard.step(got)
    layer = await wizard.pick(link, got, to)                # до памяти: отказ чтения оставляет ввод живым
    await state.update_data({wizard.KEYS[at]: value})
    await state.set_state(wizard.STATES[to])
    await show.over_typed(message, db, wizard.back(got), 0, layer, data, wizard.host(got))


async def on_name(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    name = (message.text or "").strip()
    why = chat_words.NAME_EMPTY if not name else chat_words.name_long(NAME_MAX) if len(name) > NAME_MAX else ""
    await _typed(message, kb.NAME, state, db, link, None if why else name, why, data)


async def on_devices(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await _typed(message, kb.DEVICES, state, db, link, parse_uint((message.text or "").strip(), 0, DEVICES_MAX),
                 terms.BAD_DEVICES, data)


async def on_traffic(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await _typed(message, kb.TRAFFIC, state, db, link, parse_uint((message.text or "").strip(), 0, TRAFFIC_GB_MAX),
                 terms.BAD_TRAFFIC, data)


# ── срок: заведение и приглашение ────────────────────────────────────────────

async def _stale(cb: CallbackQuery, state: FSMContext, db: Db, ctx: dict[str, Any]) -> None:
    """Мастера нет: всплывашка, кнопки нажатого прочь, главная новым сообщением (прежнее живое меню уходит). Идёт
    нажатие, пришедшее раньше, — молча, только снять спиннер: нажатое сообщение сейчас займёт его итог."""
    if presses.earlier(cb):
        await cb.answer()
        return
    await cb.answer(toast_cap(words.STALE_DIALOG), show_alert=True)
    bot, place, mid = show.origin(cb)
    if await db.run(nav.live, place) != mid:
        await show.mute(bot, db, place.chat, mid)          # живое меню уберёт показ главной — второй раз не трогать
    parts = await screens.render("main", 0, ctx, place=place, state=state, db=db)
    if parts is not None:
        await show.send_menu_to(bot, db, place, *parts)


async def _over(state: FSMContext, opened: wizard.Got) -> None:
    """Мастер кончился; открыт тем временем другой диалог — его не трогаем."""
    if await dialog.settle(state, opened, {}):
        await state.clear()


async def _create(link: Link, answers: tuple[str, int, int], kind: str) -> Profile:
    name, devices, gb = answers
    p: Profile = await link.of(people_api.Api, "people").create(name, devices, kind, Bytes(gb * GB))
    return p


async def _invited(cb: CallbackQuery, db: Db, link: Link, clock: Clock, port: Any, p: Profile) -> str:
    """Приглашение под мастером; не вышло — слова отказа."""
    bot, place, _ = show.origin(cb)
    try:
        await show.below(bot, db, place, await invite.issue(link, clock, port, bot, p, new=True))
    except Exception as e:                                 # noqa: BLE001 — профиль уже заведён: о нём скажет карточка
        kind = errors.unsure(e) or errors.kind_of(e)
        errors.note(e, kind)
        return "" if kind == "repeat" else errors.said(kind)      # тот же выпуск ещё идёт: приглашение пришлёт он
    return ""


async def on_period(cb: CallbackQuery, callback_data: PeriodCB, state: FSMContext, db: Db, link: Link,
                    clock: Clock, port: Any, **data: Any) -> None:
    ctx = dict(state=state, link=link, clock=clock, port=port)
    opened = await dialog.take(state, kb.CREATE)
    if opened is None:                     # мастера нет или его срок уже нажат и ждёт агента
        await _stale(cb, state, db, dict(data, **ctx))
        return
    answers = wizard.answers(opened)
    if answers is None:                    # кнопка прежнего мастера, а открытый ещё не дошёл до срока
        await state.clear()
        await _stale(cb, state, db, dict(data, **ctx))
        return
    try:
        p = await _create(link, answers, callback_data.kind)
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is None:
            await dialog.reopen(state, opened, kb.CREATE)
            await errors.refused(cb, e, {**common.GONE, KIND: kinds_words.unknown(callback_data.kind)})
            return
        errors.note(e, unsure)
        await _over(state, opened)
        place = show.origin(cb)[1]
        await outcome.done_here(cb, db, lambda: listing.parts(link, place, gateways=gateways_of(data)), data, fail=errors.said(unsure),
                                trace=errors.line(unsure), **ctx)
        return
    except BaseException:
        await dialog.reopen(state, opened, kb.CREATE)       # срыв иного рода — мастер тоже жив, слова — входа
        raise
    await _over(state, opened)
    fail = await _invited(cb, db, link, clock, port, p)
    await outcome.done_here(cb, db, (CARD, int(p.id)), data, fail=fail, **ctx)


def make_router() -> Router:
    router = Router(name="admin.profiles.create")
    router.callback_query(Menu.filter(F.action.in_(frozenset(kb.HOSTS))))(on_start)
    router.callback_query(Menu.filter(F.action.in_(frozenset(wizard.KEYS))))(on_change)
    router.callback_query(PresetCB.filter(F.kind.in_(frozenset((kb.DEVICES, kb.TRAFFIC)))))(on_number)
    router.callback_query(PeriodCB.filter(F.ctx == kb.CREATE))(on_period)
    router.message(CreateClient.name)(on_name)
    router.message(CreateClient.limit)(on_devices)
    router.message(CreateClient.traffic)(on_traffic)
    return router


__all__ = ["make_router"]
