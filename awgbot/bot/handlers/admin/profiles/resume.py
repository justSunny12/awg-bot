"""resume.py — «▶️ Снять паузу» профиля администратором: подтверждение с тумблером «уведомить», снятие, след итога
и карточка новым сообщением.

Запасной выход для человека, который запер себя паузой (Telegram у него — только через этот VPN). Паузы уже нет
(сняли из другого места, кнопка из старого сообщения) — всплывашка и карточка на месте экрана: и до подтверждения
(по `Sub.pause`), и после — отказом `not_paused` самого снятия. Диалог с тумблером «уведомить» закрывают удача и
ветка «паузы нет»; иной отказ снятия оставляет экран на месте — и тумблер в диалоге тем, что на экране, иначе
повтор нажатия ушёл бы с умолчанием, а не с тем, что видит человек.

Чего бот не решает: можно ли снять (отказ `subscription.resume` с кодом), сколько дней пауза шла и каким стал
конец — ответ агента; кому сказать о снятии — агент по аргументу `notify`.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import NOT_PAUSED, Resumed, Sub
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common, notify
from awgbot.bot.keyboards.profiles import resume as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.profiles import resume as words
from awgbot.render.textfmt.atoms import Toast
from awgbot.render.textfmt.base import profile_link

# паузы нет — особый путь (всплывашка и карточка), его ловит обработчик до таблицы
FAILS: Final = common.GONE


def _who(p: Profile, port: Any) -> str:
    return profile_link(p.name, int(p.id), common.bot_name(port), admin=p.admin)


def _ctx(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, clock: Clock, port: Any,
         data: dict[str, Any]) -> dict[str, Any]:
    """Данные обновления для сборщиков реестра экранов."""
    data.pop("bot", None)
    return dict(data, chat_id=show.origin(cb)[1], state=state, db=db, link=link, clock=clock, port=port)


async def _not_paused(cb: CallbackQuery, n: int, ctx: dict[str, Any]) -> None:
    """Паузы нет: всплывашка, затем карточка на месте экрана. Профиль пропал — вид `cl` отдаёт главную; пропал
    между чтениями карточки — экрана нет, остаётся одна всплывашка."""
    await cb.answer(Toast.not_paused, show_alert=True)
    shown = await screens.render("cl", n, **ctx)
    if shown is not None:
        await show.edit(cb, ctx["db"], *shown)


async def _ask(link: Link, port: Any, n: int, on: bool) -> tuple[str, InlineKeyboardMarkup]:
    """Подтверждение снятия с тумблером; профиля нет — отказ `no_profile` наружу."""
    p = await common.profile(link, n)
    return words.resume_ask(_who(p, port)), kb.resume_pause_kb(n, notify=on)


async def on_resume(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    port: Any = None, **data: Any) -> None:
    """«▶️ Снять паузу» карточки: подтверждение, «уведомить» — включён; паузы нет — всплывашка и карточка."""
    n = callback_data.client_id
    try:
        got = common.batch_ok(await link.batch(link.of(users_api.Api, "users").get.call(n),
                                               link.of(subscription_api.Api, "subscription").get.call(n)))
    except RemoteError as e:
        await common.refused(cb, e, FAILS)
        return
    p: Profile = got[0]
    sub: Sub = got[1]
    if sub.pause is None:
        await _not_paused(cb, n, _ctx(cb, state, db, link, clock, port, data))
        return
    await state.clear()
    await notify.reset_notify(state)
    await show.edit(cb, db, words.resume_ask(_who(p, port)), kb.resume_pause_kb(n, notify=True))
    await cb.answer()


async def on_toggle(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link,
                    port: Any = None, **_: Any) -> None:
    on = not await notify.notify_on(state)
    try:
        shown = await _ask(link, port, callback_data.client_id, on)
    except RemoteError as e:
        await common.refused(cb, e, FAILS)
        return
    await state.update_data({notify.KEY: on})
    await show.edit(cb, db, *shown)
    await cb.answer()


async def on_yes(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                 port: Any = None, **data: Any) -> None:
    """Подтверждено — снятие с «уведомить» из данных диалога; всплывашка, след итога, карточка новым."""
    n = callback_data.client_id
    on = await notify.notify_on(state)
    ctx = _ctx(cb, state, db, link, clock, port, data)
    try:
        p = await common.profile(link, n)
        done: Resumed = await link.of(subscription_api.Api, "subscription").resume(n, on)
    except RemoteError as e:
        if common.why(e) == NOT_PAUSED:
            await state.clear()
            await _not_paused(cb, n, ctx)
            return
        await common.refused(cb, e, FAILS)
        return
    await state.clear()
    await cb.answer(Toast.pause_lifted)
    await show.edit(cb, db, words.resumed_note(clock, _who(p, port), int(done.days), done.end))
    message = cb.message
    if not isinstance(message, Message):
        return
    # профиль пропал — вид `cl` отдаёт главную; пропал между чтениями карточки — экрана нет, остаётся след
    shown = await screens.render("cl", n, **ctx)
    if shown is not None:
        await show.send_menu(message, db, *shown, keep=show.origin(cb)[2])


def make_router() -> Router:
    router = Router(name="admin.profiles.resume")
    router.callback_query(ClientCB.filter(F.action == "resume_pause"))(on_resume)
    router.callback_query(ClientCB.filter(F.action == "ntf_resume"))(on_toggle)
    router.callback_query(ClientCB.filter(F.action == "resume_pause_yes"))(on_yes)
    return router


__all__ = ["make_router"]
