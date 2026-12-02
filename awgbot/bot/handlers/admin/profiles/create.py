"""create.py — новый профиль у администратора: имя → лимит устройств → лимит трафика → срок, затем приглашение.

Шаги мастера — данные диалога (`CreateClient`): имя, места, трафик в ГБ; срок — кнопкой, вид периода — в ней.
Срок заводит профиль и выпускает код приглашения — пара «завести → выпустить» двумя действиями одной обработки:
заведение кода не отдаёт, поэтому повтор доставки нажатия получает тот же профиль, а не второй. Выпуск на повторе
отвечает «код уже выдан»: диалог уже закрыт, на месте мастера — карточка заведённого профиля (останься мастер,
следующее нажатие срока завело бы второй профиль), всплывашка — слова входа о выданном коде.

Числа и имя вне границ договора агенту не уходят — переспрос (провод отверг бы их до операции, и вместо
переспроса человек увидел бы внутреннюю ошибку). Виды периода и их подписи — `subscription.kinds`; вида нет в
настройках — отказ операции, диалог жив: срок можно выбрать снова. Данных мастера нет (бот перезапускался, кнопка
старого мастера) — всплывашка, кнопки нажатого прочь, главная новым сообщением.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import KindLabel
from awgbot.agent.users.model import Profile
from awgbot.bot import screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu, PeriodCB, PresetCB
from awgbot.bot.handlers.admin.profiles import card, common, invite
from awgbot.bot.inputs import DEVICES_MAX, NAME_MAX, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.keyboards.profiles import create as kb
from awgbot.bot.states import CreateClient
from awgbot.bot.store import Db, content, nav
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render import chat as chat_words
from awgbot.render.clock import Clock
from awgbot.render.profiles import create as words
from awgbot.render.profiles import edit as edit_words
from awgbot.render.textfmt.atoms import toast_cap

GB: Final = 2 ** 30
KIND: Final = "kind"                  # `people.create`: вида периода нет в настройках
SHOWN_ONCE: Final = "shown_once"      # выпуск под ключом, исход которого уже отдан


def _bot(message: Message) -> Bot:
    if message.bot is None:
        raise RuntimeError("message without bot")
    return message.bot


async def _keep(db: Db, message: Message) -> None:
    """Ввод человека — служебный: уходит вместе с приглашением, когда приходит следующий шаг."""
    await db.run(content.add, message.chat.id, message.message_id)


async def _next(message: Message, db: Db, text: str, markup: InlineKeyboardMarkup) -> None:
    """Следующий шаг мастера после ввода: приглашение и ввод прочь, шаг — новым сообщением."""
    await show.cleanup_content(_bot(message), db, message.chat.id)
    await show.send_menu(message, db, text, markup)


async def _period(link: Link, name: str, devs: int, gb: int) -> tuple[str, InlineKeyboardMarkup]:
    kinds: list[KindLabel] = await link.of(subscription_api.Api, "subscription").kinds()
    return words.new_period(name, devs, gb), kb.period_kb([(str(k.kind), str(k.label)) for k in kinds])


async def on_start(cb: CallbackQuery, state: FSMContext, db: Db, **_: Any) -> None:
    await state.set_state(CreateClient.name)
    await show.ask_here(cb, db, state, words.NEW_NAME, "main")
    await cb.answer()


async def on_name(message: Message, state: FSMContext, db: Db, **_: Any) -> None:
    name = (message.text or "").strip()
    await _keep(db, message)
    if not name:
        await show.ask_tracked(message, db, edit_words.NAME_EMPTY)
        return
    if len(name) > NAME_MAX:
        await show.ask_tracked(message, db, edit_words.name_long(NAME_MAX))
        return
    await state.update_data(name=name)
    await state.set_state(CreateClient.limit)
    await _next(message, db, words.new_devs(name), kb.new_profile_devs_kb())


async def on_devs_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, **_: Any) -> None:
    """Пресет — сразу шаг трафика на месте нажатого; «✏️ Другое» — приглашение к числу."""
    name = str((await state.get_data()).get("name") or "")
    if callback_data.val < 0:
        await show.ask_here(cb, db, state, words.new_devs_other(name), "main")
        await cb.answer()
        return
    limit = int(callback_data.val)
    await state.update_data(limit=limit)
    await state.set_state(CreateClient.traffic)
    await show.edit(cb, db, words.new_traffic(name, limit), kb.new_profile_traffic_kb())
    await cb.answer()


async def on_limit_input(message: Message, state: FSMContext, db: Db, **_: Any) -> None:
    limit = parse_uint((message.text or "").strip(), 0, DEVICES_MAX)
    await _keep(db, message)
    if limit is None:
        await show.ask_tracked(message, db, edit_words.NUMBER_BAD_LIMIT)
        return
    name = str((await state.get_data()).get("name") or "")
    await state.update_data(limit=limit)
    await state.set_state(CreateClient.traffic)
    await _next(message, db, words.new_traffic(name, limit), kb.new_profile_traffic_kb())


async def on_traffic_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, link: Link,
                            **_: Any) -> None:
    data = await state.get_data()
    name, limit = str(data.get("name") or ""), int(data.get("limit") or 0)
    if callback_data.val < 0:
        await show.ask_here(cb, db, state, words.new_traffic_other(name, limit), "main")
        await cb.answer()
        return
    shown = await _period(link, name, limit, int(callback_data.val))
    await state.update_data(traffic_gb=int(callback_data.val))
    await show.edit(cb, db, *shown)
    await cb.answer()


async def on_traffic_input(message: Message, state: FSMContext, db: Db, link: Link, **_: Any) -> None:
    gb = parse_uint((message.text or "").strip(), 0, TRAFFIC_GB_MAX)
    await _keep(db, message)
    if gb is None:
        await show.ask_tracked(message, db, edit_words.NUMBER_BAD_TRAFFIC)
        return
    data = await state.get_data()
    name, limit = str(data.get("name") or ""), int(data.get("limit") or 0)
    shown = await _period(link, name, limit, gb)
    await state.update_data(traffic_gb=gb)
    await _next(message, db, *shown)


async def _stale(cb: CallbackQuery, state: FSMContext, db: Db, ctx: dict[str, Any]) -> None:
    """Мастера нет: всплывашка, кнопки нажатого прочь, главная новым сообщением (прежнее живое меню гаснет)."""
    await state.clear()
    await cb.answer(toast_cap(words.STALE_DIALOG), show_alert=True)
    bot, chat, mid = show.origin(cb)
    if await db.run(nav.live, chat) != mid:
        await show.dim(bot, chat, mid)          # живое меню погасит показ главной — второй раз не трогать
    ctx.pop("bot", None)
    ctx.pop("chat_id", None)
    parts = await screens.render("main", chat_id=chat, state=state, db=db, **ctx)
    if parts is not None:
        await show.send_menu_to(bot, db, chat, *parts)


async def on_period(cb: CallbackQuery, callback_data: PeriodCB, state: FSMContext, db: Db, link: Link,
                    clock: Clock, port: Any, **ctx: Any) -> None:
    data = await state.get_data()
    name, limit, traffic = data.get("name"), data.get("limit"), data.get("traffic_gb")
    if not name or limit is None or traffic is None:      # ноль мест и трафика — «без лимита», а не пусто
        await _stale(cb, state, db, dict(ctx, link=link, clock=clock, port=port))
        return
    try:
        p: Profile = await link.of(people_api.Api, "people").create(
            str(name), int(limit), callback_data.kind, Bytes(int(traffic) * GB))
    except RemoteError as e:
        await common.refused(cb, e, {KIND: words.unknown_kind(callback_data.kind)})     # диалог жив
        return
    await state.clear()
    try:
        shown = await invite.issue(link, clock, port, p, new=True)
    except RemoteError as e:
        if common.why(e) != SHOWN_ONCE:
            raise
        await show.edit(cb, db, *await card.parts(link, clock, p))
        await cb.answer(toast_cap(chat_words.SHOWN_ONCE), show_alert=True)
        return
    await cb.answer()
    await show.drop_message(cb, db)
    bot, chat, _ = show.origin(cb)
    await show.send_menu_to(bot, db, chat, *shown)


def make_router() -> Router:
    router = Router(name="admin.profiles.create")
    router.callback_query(Menu.filter(F.action == "add_client"))(on_start)
    router.callback_query(PresetCB.filter(F.kind == "new_devs"), CreateClient.limit)(on_devs_preset)
    router.callback_query(PresetCB.filter(F.kind == "new_traffic"), CreateClient.traffic)(on_traffic_preset)
    router.callback_query(PeriodCB.filter(F.ctx == kb.CREATE))(on_period)
    router.message(CreateClient.name)(on_name)
    router.message(CreateClient.limit)(on_limit_input)
    router.message(CreateClient.traffic)(on_traffic_input)
    return router


__all__ = ["make_router"]
