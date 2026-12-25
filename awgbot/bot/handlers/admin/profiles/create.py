"""create.py — новый профиль у администратора: имя → лимит устройств → лимит трафика → срок, затем приглашение.

Шаги мастера — данные диалога (`CreateClient`): имя, места, трафик в ГБ; срок — кнопкой, вид периода — в ней.
Срок заводит профиль и выпускает код приглашения — пара «завести → выпустить» двумя действиями одной обработки:
заведение кода не отдаёт, поэтому повтор доставки нажатия получает тот же профиль, а не второй. Заведение удалось —
мастера больше нет: диалог помнит только номер заведённого (`MADE`), и следующее нажатие срока лишь выпускает код.
Любой отказ выпуска («код уже выдан» на повторе, нет ответа в срок, замок другого писателя) — на месте мастера
карточка заведённого профиля живым меню (останься мастер, следующее нажатие срока завело бы второй профиль), диалог
закрыт, слова отказа — входа. Не собралась и карточка — мастер остаётся с `MADE`: следующее нажатие срока выпускает
код тому же профилю. Заведённый тем временем пропал — мастер устарел: слова устаревшего диалога и главная, а не
всплывашка «профиля нет» на каждом следующем нажатии.

Числа и имя вне границ договора агенту не уходят — переспрос (провод отверг бы их до операции, и вместо
переспроса человек увидел бы внутреннюю ошибку). Виды периода и их подписи — `subscription.kinds`; вида нет в
настройках — отказ операции, диалог жив: срок можно выбрать снова. Данных мастера нет (бот перезапускался, кнопка
старого мастера) — всплывашка, кнопки нажатого прочь, главная новым сообщением. Ответа на заведение нет (нет в
срок, оборвано, соединение закрылось) — заведён ли профиль, неизвестно: мастер закрыт, на его месте — список
профилей, прочитанный заново, с итогом «⚠️ …». Мастер — диалог (`bot/dialog.py`):
срок закрывает его до заведения — второе нажатие, пришедшее, пока первое ждёт агента, второго профиля не заводит и
данных мастера не трогает: они — идущего первого (его отказ возвращает мастер целым) или уже другого диалога.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import KIND, KindLabel
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, errors, outcome, presses, screens, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu, PeriodCB, PresetCB
from awgbot.bot.handlers.admin.profiles import common, invite, listing
from awgbot.bot.inputs import DEVICES_MAX, GB, NAME_MAX, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.keyboards.profiles import create as kb
from awgbot.bot.place import Place
from awgbot.bot.profiles import card
from awgbot.bot.states import CreateClient
from awgbot.bot.store import Db, nav
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render import chat as chat_words
from awgbot.render.clock import Clock
from awgbot.render.profiles import create as words
from awgbot.render.profiles import kinds as kinds_words
from awgbot.render.profiles import terms
from awgbot.render.textfmt.atoms import fail, toast_cap

MADE: Final = "made"                  # номер заведённого профиля: мастер кончился, осталось выпустить код


def _bot(message: Message) -> Bot:
    if message.bot is None:
        raise RuntimeError("message without bot")
    return message.bot


async def _next(message: Message, db: Db, text: str, markup: InlineKeyboardMarkup) -> None:
    """Следующий шаг мастера после ввода: приглашение и ввод прочь, шаг — новым сообщением."""
    await tidy.cleanup_content(_bot(message), db, Place.of(message))
    await show.send_menu(message, db, text, markup)


async def _period(link: Link, name: str, devs: int, gb: int) -> tuple[str, InlineKeyboardMarkup]:
    kinds: list[KindLabel] = await link.of(subscription_api.Api, "subscription").kinds()
    return words.new_period(name, devs, gb), kb.period_kb([(str(k.kind), str(k.label)) for k in kinds])


async def on_start(cb: CallbackQuery, state: FSMContext, db: Db, **_: Any) -> None:
    await state.set_state(CreateClient.name)
    await state.update_data({MADE: None})      # заведённый прошлым мастером к новому отношения не имеет
    await dialog.opened(state, kb.CREATE)
    await show.ask_here(cb, db, state, words.NEW_NAME, "main")
    await cb.answer()


async def on_name(message: Message, state: FSMContext, db: Db, **_: Any) -> None:
    name = (message.text or "").strip()
    await show.keep_input(db, message)
    if not name:
        await show.ask_tracked(message, db, fail(chat_words.NAME_EMPTY))
        return
    if len(name) > NAME_MAX:
        await show.ask_tracked(message, db, fail(chat_words.name_long(NAME_MAX)))
        return
    await state.update_data(name=name)
    await state.set_state(CreateClient.limit)
    await _next(message, db, words.new_devs(name), kb.new_profile_devs_kb())


async def on_devs_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, **_: Any) -> None:
    """Пресет — сразу шаг трафика на месте нажатого; «✏️ Другое» — приглашение к числу."""
    name = str((await dialog.alive(state, kb.CREATE)).get("name") or "")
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
    await show.keep_input(db, message)
    if limit is None:
        await show.ask_tracked(message, db, fail(terms.BAD_DEVICES))
        return
    name = str((await state.get_data()).get("name") or "")
    await state.update_data(limit=limit)
    await state.set_state(CreateClient.traffic)
    await _next(message, db, words.new_traffic(name, limit), kb.new_profile_traffic_kb())


async def on_traffic_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, link: Link,
                            **_: Any) -> None:
    data = await dialog.alive(state, kb.CREATE)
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
    await show.keep_input(db, message)
    if gb is None:
        await show.ask_tracked(message, db, fail(terms.BAD_TRAFFIC))
        return
    data = await state.get_data()
    name, limit = str(data.get("name") or ""), int(data.get("limit") or 0)
    shown = await _period(link, name, limit, gb)
    await state.update_data(traffic_gb=gb)
    await _next(message, db, *shown)


async def _stale(cb: CallbackQuery, state: FSMContext, db: Db, ctx: dict[str, Any], *, drop: bool = True) -> None:
    """Мастера нет (или заведённый им пропал): всплывашка, кнопки нажатого прочь, главная новым сообщением (прежнее
    живое меню гаснет). `drop` — данные диалога свои и убираются; чужие (или идущего нажатия) не трогаем. Идёт
    нажатие, пришедшее раньше, — молча, только снять спиннер: нажатое сообщение сейчас займёт его итог."""
    if drop:
        await state.clear()
    if presses.earlier(cb):
        await cb.answer()
        return
    await cb.answer(toast_cap(words.STALE_DIALOG), show_alert=True)
    bot, place, mid = show.origin(cb)
    if await db.run(nav.live, place) != mid:
        await show.dim(bot, place.chat, mid)          # живое меню погасит показ главной — второй раз не трогать
    parts = await screens.render("main", 0, ctx, place=place, state=state, db=db)
    if parts is not None:
        await show.send_menu_to(bot, db, place, *parts)


async def on_period(cb: CallbackQuery, callback_data: PeriodCB, state: FSMContext, db: Db, link: Link,
                    clock: Clock, port: Any, **ctx: Any) -> None:
    data = await dialog.take(state, kb.CREATE)
    if data is None:                       # мастера нет или его срок уже нажат и ждёт агента
        await _stale(cb, state, db, dict(ctx, link=link, clock=clock, port=port), drop=False)
        return
    made = data.get(MADE)
    try:
        if made is not None:
            p = await common.profile(link, int(made))
        else:
            name, limit, traffic = data.get("name"), data.get("limit"), data.get("traffic_gb")
            if not name or limit is None or traffic is None:      # ноль мест и трафика — «без лимита», а не пусто
                await _stale(cb, state, db, dict(ctx, link=link, clock=clock, port=port))
                return
            p = await link.of(people_api.Api, "people").create(
                str(name), int(limit), callback_data.kind, Bytes(int(traffic) * GB))
    except RemoteError as e:
        if made is not None and errors.why(e) == NO_PROFILE:
            await _stale(cb, state, db, dict(ctx, link=link, clock=clock, port=port))
            return
        unsure = errors.unsure(e) if made is None else None
        if unsure is not None:
            # заведён ли профиль, неизвестно: мастер не возвращается (повтор срока завёл бы второй), на его месте —
            # список профилей, прочитанный заново, с отказом поверх: заведённый в нём виден
            errors.note(e, unsure)
            await dialog.settle(state, data, {})
            place = show.origin(cb)[1]
            await outcome.done_here(cb, db, lambda: listing.parts(link, place), ctx, fail=errors.said(unsure),
                                    trace=errors.line(unsure), state=state, link=link, clock=clock, port=port)
            return
        await dialog.reopen(state, data, kb.CREATE)
        await errors.refused(cb, e, {**common.GONE, KIND: kinds_words.unknown(callback_data.kind)})     # диалог жив
        return
    except BaseException:
        await dialog.reopen(state, data, kb.CREATE)       # срыв иного рода — диалог тоже жив, слова — входа
        raise
    await dialog.settle(state, data, {MADE: int(p.id)})     # мастер кончился, взятие помнится до выпуска
    bot, place, _ = show.origin(cb)
    try:
        shown = await invite.issue(link, clock, port, bot, p, new=True)
    except RemoteError:
        # мастер кончился: на его месте — карточка живым меню; не собралась и она — `MADE` остаётся, диалог снова жив,
        # и следующее нажатие срока выпускает код тому же профилю
        try:
            s = await card.seen(link, int(p.id))
            if s is not None:
                await show.edit_nav(cb, db, *card.parts(clock, s))
        except BaseException:
            await dialog.reopen(state, data, kb.CREATE)
            raise
        await state.clear()
        raise
    except BaseException:
        await dialog.reopen(state, data, kb.CREATE)       # срыв иного рода — `MADE` остаётся, повтор срока выпускает
        raise
    await state.clear()
    await cb.answer()
    await show.drop_message(cb, db)
    await show.send_issued(bot, db, place, *shown)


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
