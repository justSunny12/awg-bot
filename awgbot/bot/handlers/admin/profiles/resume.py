"""resume.py — «▶️ Снять паузу» профиля администратором: подтверждение с тумблером «уведомить», снятие, след итога
и карточка новым сообщением.

Запасной выход для человека, который запер себя паузой (Telegram у него — только через этот VPN). Паузы уже нет
(сняли из другого места, кнопка из старого сообщения) — всплывашка и карточка на месте экрана: и до подтверждения
(по `Sub.pause`), и после — отказом `not_paused` самого снятия. Диалог с тумблером «уведомить» закрывают удача и
ветка «паузы нет»; иной отказ снятия оставляет экран на месте — и тумблер в диалоге тем, что на экране, иначе
повтор нажатия ушёл бы с умолчанием, а не с тем, что видит человек. Подтверждение — диалог (`bot/dialog.py`): его
кнопки после закрытия отвечают как устаревшие, а снятие закрывает его до вызова агента — двойной тап снимает один раз.

Чего бот не решает: можно ли снять (отказ `subscription.resume` с кодом), сколько дней пауза шла и каким стал
конец — ответ агента; кому сказать о снятии — агент по аргументу `notify`.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import NOT_PAUSED, Resumed, Sub
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, errors, links, outcome, reads, screens, show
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
LIFT: Final = "resume"                 # вид диалога подтверждения


def _who(p: Profile, port: Any) -> str:
    return profile_link(p.name, int(p.id), links.bot_name(port), admin=p.admin)


async def _not_paused(cb: CallbackQuery, db: Db, n: int, data: dict[str, Any], **ctx: Any) -> None:
    """Паузы нет: всплывашка, затем карточка на месте экрана. Профиль пропал — вид `cl` отдаёт главную; пропал
    между чтениями карточки — экрана нет, остаётся одна всплывашка."""
    await cb.answer(Toast.not_paused, show_alert=True)
    shown = await screens.render("cl", n, data, place=show.origin(cb)[1], db=db, **ctx)
    if shown is not None:
        await show.edit(cb, db, *shown)


async def on_resume(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    port: Any = None, **data: Any) -> None:
    """«▶️ Снять паузу» карточки: подтверждение, «уведомить» — включён; паузы нет — всплывашка и карточка."""
    n = callback_data.client_id
    try:
        got = reads.batch_ok(await link.batch(link.of(users_api.Api, "users").get.call(n),
                                              link.of(subscription_api.Api, "subscription").get.call(n)), NO_PROFILE)
    except RemoteError as e:
        await errors.refused(cb, e, FAILS)
        return
    p: Profile = got[0]
    sub: Sub = got[1]
    if sub.pause is None:
        await _not_paused(cb, db, n, data, state=state, link=link, clock=clock, port=port)
        return
    await state.clear()
    await notify.reset_notify(state)
    await dialog.opened(state, LIFT, n)
    await show.edit(cb, db, words.resume_ask(_who(p, port)), kb.resume_pause_kb(n, notify=True))
    await cb.answer()


async def on_toggle(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link,
                    port: Any = None, **_: Any) -> None:
    n = callback_data.client_id
    try:
        p = await common.profile(link, n)
    except RemoteError as e:
        await errors.refused(cb, e, FAILS)
        return
    on = not bool((await dialog.alive(state, LIFT, n)).get(notify.KEY, True))
    await state.update_data({notify.KEY: on})
    await show.edit(cb, db, words.resume_ask(_who(p, port)), kb.resume_pause_kb(n, notify=on))
    await cb.answer()


async def on_yes(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                 port: Any = None, **data: Any) -> None:
    """Подтверждено — снятие с «уведомить» из данных диалога; всплывашка, след итога, карточка новым."""
    n = callback_data.client_id
    ctx = dict(state=state, link=link, clock=clock, port=port)
    try:
        p = await common.profile(link, n)
        async with dialog.acting(state, LIFT, n) as opened:
            done: Resumed = await link.of(subscription_api.Api, "subscription").resume(
                n, bool(opened.get(notify.KEY, True)))
    except RemoteError as e:
        if errors.why(e) == NOT_PAUSED:
            await state.clear()
            await _not_paused(cb, db, n, data, **ctx)
            return
        await errors.refused(cb, e, FAILS)
        return
    await state.clear()
    # профиль пропал — вид `cl` отдаёт главную; пропал между чтениями карточки — главная помощником показа
    await outcome.done_anew(cb, db, words.resumed_note(clock, _who(p, port), int(done.days), done.end), ("cl", n), data,
                         toast=Toast.pause_lifted, **ctx)


def make_router() -> Router:
    router = Router(name="admin.profiles.resume")
    router.callback_query(ClientCB.filter(F.action == "resume_pause"))(on_resume)
    router.callback_query(ClientCB.filter(F.action == "ntf_resume"))(on_toggle)
    router.callback_query(ClientCB.filter(F.action == "resume_pause_yes"))(on_yes)
    return router


__all__ = ["make_router"]
