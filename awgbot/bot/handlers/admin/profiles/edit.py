"""edit.py — «✏️ Изменить» профиля у администратора: экран правки (вид `edit` реестра экранов — возврат после ввода
и «✖️ Отмена» под приглашением), имя, лимит устройств и лимит трафика профиля, тумблер «уведомить» на экранах
лимитов.

Пресет применяется сразу, без подтверждения: экран правки на месте нажатого с итогом первой строкой; экран правки
не собрался — главная, и итог на ней называет профиль ссылкой (на главной не видно, чей лимит). «✏️ Другое» —
приглашение к вводу; после записи приглашение и ввод убираются, экран правки — новым сообщением с итогом. Диалог
ввода лимита закрывается записью, а не до неё: отказ записи оставляет его открытым — человек повторяет ввод. Диалог
имени закрывается до записи, как в 4.2.0: отказ записи имени — ответ входа, новое имя — снова через «✏️ Имя». Число
и имя вне границ договора агенту не уходят (провод отверг бы их до операции, и вместо переспроса человек увидел бы
внутреннюю ошибку) — переспрос. Ввод имени — диалог `cli_name`: взят до записи, второе сообщение, пришедшее вместе с
первым, уходит мимо и не присылает главной поверх итога. Экран лимита — диалог (`bot/dialog.py`): тумблер и пресеты закрытого или чужого
экрана отвечают как устаревшие, пресет закрывает диалог до записи — двойной тап пишет один раз, отказ записи
оставляет экран живым.

Чего бот не решает: кому и что сказать о правке — агент по аргументу `notify` (тумблер — данные диалога, на
каждом новом экране лимита снова «уведомить»); можно ли добавить устройство при пределе ниже занятого — места
(`devices.seats`) лишь показываются в итоге. Прежнее значение для итога «3 → 5» — чтением до действия: ответ
действия его не несёт; занятые места — тоже до действия, одной пачкой с профилем: между действием и экраном после
него обработчик агента не читает (экран собирает помощник показа).
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, errors, links, outcome, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, PresetCB
from awgbot.bot.handlers.admin.profiles import common, notify
from awgbot.bot.inputs import DEVICES_MAX, GB, NAME_MAX, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.keyboards.profiles import edit as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.states import EditLimit, EditName, EditTrafficLimit
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render import chat as chat_words
from awgbot.render.clock import Clock
from awgbot.render.profiles import edit as words
from awgbot.render.profiles import terms
from awgbot.render.textfmt.base import profile_link

PROFILE: Final = "client"                          # цель ввода лимита трафика: профиль (у устройства — свой путь)
TOGGLES: Final = frozenset({"ntf_cli_devs", "ntf_cli_traffic"})
DEVS: Final = "cli_devs"                           # вид диалога экрана лимита устройств
TRAFFIC: Final = "cli_traffic"                     # вид диалога экрана лимита трафика
NAME: Final = "cli_name"                           # вид диалога ввода имени


def _users(link: Link) -> Any:
    return link.of(users_api.Api, "users")


def _seats(link: Link) -> Any:
    return link.of(devices_api.Api, "devices").seats


def _month(link: Link) -> Any:
    return link.of(traffic_api.Api, "traffic").month


async def _terms(link: Link, profile: int, *more: Any) -> list[Any]:
    """Подписка и трафик профиля (и `more`) одной пачкой — по правилу пачки раздела (`reads.batch_ok`)."""
    return reads.batch_ok(await link.batch(link.of(subscription_api.Api, "subscription").get.call(profile),
                                           _month(link).call(profile), *more), NO_PROFILE)


def _text(clock: Clock, p: Profile, sub: Sub, usage: Usage) -> str:
    return words.edit_text(clock, p.name, start=sub.start, end=sub.end_shown, device_limit=int(p.device_limit),
                           traffic_limit=int(usage.limit))


async def parts(link: Link, clock: Clock, p: Profile) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) экрана правки профиля `p`."""
    sub, usage = await _terms(link, int(p.id))
    return _text(clock, p, sub, usage), kb.client_edit_kb(int(p.id))


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `edit`: профиля нет, и тогда, когда он пропал между чтениями, — экрана нет (вызывающий покажет главную),
    а не упавший сборщик."""
    link: Link = ctx["link"]
    p = await common.profile_of(link, ref)
    if p is None:
        return None
    try:
        return await parts(link, ctx["clock"], p)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        return None


screens.register("edit", _screen, role=ADMIN)


# ── экран правки и имя ───────────────────────────────────────────────────────

async def on_edit(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **_: Any) -> None:
    await state.clear()
    try:
        shown = await parts(link, clock, await common.profile(link, callback_data.client_id))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await show.edit(cb, db, *shown)
    await cb.answer()


async def on_name(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link,
                  **_: Any) -> None:
    """Приглашение к имени; у профиля администратора экран-контекст — карточка (она ведёт на главную)."""
    try:
        p = await common.profile(link, callback_data.client_id)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    n = int(p.id)
    await state.set_state(EditName.value)
    await dialog.opened(state, NAME, n)
    await show.ask_here(cb, db, state, words.name_prompt(p.name), "cl" if p.admin else "edit", n, client_id=n)
    await cb.answer()


async def on_name_input(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    # профиль диалога — до первого ожидания: второе сообщение, пришедшее вместе с первым, иначе нашло бы данные уже
    # стёртыми и прислало бы главную поверх итога
    ref = int((await state.get_data()).get("client_id") or 0)
    await dialog.alive(state, NAME, ref)
    name = (message.text or "").strip()
    await show.keep_input(db, message)
    if not name:
        await show.ask_tracked(message, db, chat_words.NAME_EMPTY)
        return
    if len(name) > NAME_MAX:
        await show.ask_tracked(message, db, chat_words.name_long(NAME_MAX))
        return
    data = await dialog.claim(state, NAME, ref)       # закрыт до записи: второе сообщение — мимо
    await state.clear()
    try:
        old = await common.profile(link, ref)
        await _users(link).name_put(ref, name)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            # диалог имени закрыт до записи: отказ — итогом на экране правки, новое имя — снова через «✏️ Имя»
            await show.back_to_context(message, db, data, state=state, **dict(ctx, link=link),
                                       note=common.refusal_line(e))
            return
        await show.gone(message, db, state, dict(ctx, link=link))
        return
    await show.back_to_context(message, db, data, state=state, **dict(ctx, link=link),
                               note=words.name_note(old.name, name))


# ── лимит устройств ──────────────────────────────────────────────────────────

async def on_limit(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link,
                   **_: Any) -> None:
    n = callback_data.client_id
    try:
        p = await common.profile(link, n)
        seat: Seat = await _seats(link)(n)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    await notify.reset_notify(state)
    await dialog.opened(state, DEVS, n)
    await show.edit(cb, db, words.devs_limit_prompt(p.name, int(p.device_limit), int(seat.used)), kb.devs_limit_kb(n))
    await cb.answer()


def _who(p: Profile, port: Any) -> str:
    return profile_link(p.name, int(p.id), links.bot_name(port), admin=p.admin)


async def on_limit_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, link: Link,
                          clock: Clock, port: Any = None, **data: Any) -> None:
    """Пресет — сразу запись и экран правки с итогом (профиль пропал в ту же секунду — главная с итогом, который
    называет профиль); «✏️ Другое» — приглашение к вводу, тумблер — в данные диалога."""
    n = callback_data.ref
    try:
        if callback_data.val < 0:
            p = await common.profile(link, n)
            on = bool((await dialog.alive(state, DEVS, n)).get(notify.KEY, True))
            await state.set_state(EditLimit.value)
            await show.ask_here(cb, db, state, words.devs_limit_other_prompt(p.name, int(p.device_limit)), "edit", n,
                                client_id=n, notify=on)
            await cb.answer()
            return
        got = reads.batch_ok(await link.batch(_users(link).get.call(n), _seats(link).call(n)), NO_PROFILE)
        p, seat = got[0], got[1]
        async with dialog.acting(state, DEVS, n) as opened:
            new: Profile = await _users(link).limit_put(n, int(callback_data.val), bool(opened.get(notify.KEY, True)))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    old, limit, used = int(p.device_limit), int(new.device_limit), int(seat.used)
    await outcome.done_here(cb, db, lambda: parts(link, clock, new), data, note=words.devs_limit_note(old, limit, used),
                         away=words.devs_limit_note(old, limit, used, _who(p, port)), state=state, link=link,
                         clock=clock, port=port)


async def on_limit_input(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    limit = parse_uint((message.text or "").strip(), 0, DEVICES_MAX)
    await show.keep_input(db, message)
    if limit is None:
        await show.ask_tracked(message, db, terms.NUMBER_BAD_LIMIT)
        return
    data = await state.get_data()
    ref = data.get("client_id")
    if ref is None:
        await show.gone(message, db, state, dict(ctx, link=link))
        return
    try:
        n = int(ref)
        # взят до чтений: второе сообщение, пришедшее вместе с первым, — не вторая запись; отказ записи
        # возвращает диалог — повтор ввода
        async with dialog.acting(state, DEVS, n) as opened:
            p = await common.profile(link, n)
            seat: Seat = await _seats(link)(n)
            new: Profile = await _users(link).limit_put(n, limit, bool(opened.get(notify.KEY, True)))
        await state.clear()
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        await show.gone(message, db, state, dict(ctx, link=link))
        return
    note = words.devs_limit_note(int(p.device_limit), int(new.device_limit), int(seat.used))
    await show.back_to_context(message, db, data, state=state, **dict(ctx, link=link), note=note)


# ── лимит трафика профиля ────────────────────────────────────────────────────

async def on_traffic(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link,
                     **_: Any) -> None:
    n = callback_data.client_id
    try:
        p = await common.profile(link, n)
        usage: Usage = await _month(link)(n)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    await notify.reset_notify(state)
    await dialog.opened(state, TRAFFIC, n)
    await show.edit(cb, db, words.traffic_limit_prompt(p.name, int(usage.limit)), kb.traffic_limit_kb(n))
    await cb.answer()


async def on_traffic_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, link: Link,
                            clock: Clock, port: Any = None, **data: Any) -> None:
    n = callback_data.ref
    try:
        p = await common.profile(link, n)
        before: Usage = await _month(link)(n)
        if callback_data.val < 0:
            on = bool((await dialog.alive(state, TRAFFIC, n)).get(notify.KEY, True))
            await state.set_state(EditTrafficLimit.value)
            await show.ask_here(cb, db, state, words.traffic_limit_other_prompt(p.name, int(before.limit)), "edit", n,
                                target=PROFILE, client_id=n, notify=on)
            await cb.answer()
            return
        new = int(callback_data.val) * GB
        async with dialog.acting(state, TRAFFIC, n) as opened:
            await link.of(traffic_api.Api, "traffic").limit_profile_put(n, Bytes(new), bool(opened.get(notify.KEY, True)))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    was = int(before.limit)
    await outcome.done_here(cb, db, lambda: parts(link, clock, p), data, note=words.traffic_limit_note(was, new),
                         away=words.traffic_limit_note(was, new, _who(p, port)), state=state, link=link, clock=clock,
                         port=port)


async def _for_profile(message: Message, state: FSMContext) -> bool:
    """Ввод лимита трафика профиля, а не устройства: тот же шаг диалога у предела устройства — не этого раздела."""
    return (await state.get_data()).get("target") == PROFILE


async def on_traffic_input(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    value = parse_uint((message.text or "").strip(), 0, TRAFFIC_GB_MAX)
    await show.keep_input(db, message)
    if value is None:
        await show.ask_tracked(message, db, terms.NUMBER_BAD_TRAFFIC)
        return
    data = await state.get_data()
    ref = data.get("client_id")
    if ref is None:
        await show.gone(message, db, state, dict(ctx, link=link))
        return
    try:
        n = int(ref)
        async with dialog.acting(state, TRAFFIC, n) as opened:      # как у лимита устройств
            before: Usage = await _month(link)(n)
            await link.of(traffic_api.Api, "traffic").limit_profile_put(n, Bytes(value * GB),
                                                                        bool(opened.get(notify.KEY, True)))
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        await show.gone(message, db, state, dict(ctx, link=link))
        return
    await state.clear()
    note = words.traffic_limit_note(int(before.limit), value * GB)
    await show.back_to_context(message, db, data, state=state, **dict(ctx, link=link), note=note)


# ── тумблер «уведомить» на экранах лимитов ───────────────────────────────────

async def on_toggle(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link,
                    **_: Any) -> None:
    """Перевернуть тумблер и перерисовать экран, на котором он стоит."""
    n = callback_data.client_id
    devs = callback_data.action == "ntf_cli_devs"
    try:
        p = await common.profile(link, n)
        if devs:
            seat: Seat = await _seats(link)(n)
            text = words.devs_limit_prompt(p.name, int(p.device_limit), int(seat.used))
        else:
            usage: Usage = await _month(link)(n)
            text = words.traffic_limit_prompt(p.name, int(usage.limit))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    on = not bool((await dialog.alive(state, DEVS if devs else TRAFFIC, n)).get(notify.KEY, True))
    markup = kb.devs_limit_kb(n, on) if devs else kb.traffic_limit_kb(n, on)
    await state.update_data({notify.KEY: on})
    await show.edit(cb, db, text, markup)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.profiles.edit")
    router.callback_query(ClientCB.filter(F.action == "edit"))(on_edit)
    router.callback_query(ClientCB.filter(F.action == "edit_name"))(on_name)
    router.callback_query(ClientCB.filter(F.action == "edit_limit"))(on_limit)
    router.callback_query(ClientCB.filter(F.action == "edit_traffic"))(on_traffic)
    router.callback_query(ClientCB.filter(F.action.in_(TOGGLES)))(on_toggle)
    router.callback_query(PresetCB.filter(F.kind == "cli_devs"))(on_limit_preset)
    router.callback_query(PresetCB.filter(F.kind == "cli_traffic"))(on_traffic_preset)
    router.message(EditName.value)(on_name_input)
    router.message(EditLimit.value)(on_limit_input)
    router.message(EditTrafficLimit.value, _for_profile)(on_traffic_input)
    return router


__all__ = ["make_router", "parts"]
