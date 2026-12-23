"""extend.py — «⏱ Продлить» профиля у администратора: экран продления (вид `extend` реестра экранов — ссылка
`/start extend-<n>` из «Истекают» и кнопка уведомления), тумблеры остатка и «уведомить», продление выбранным
сроком.

Срок срабатывает сразу, поэтому тумблеры стоят выше сроков: остаток — в колбэке (переживает перезапуск), «уведомить»
— в данных диалога. После продления — всплывашка с новым концом, нажатое сообщение становится следом итога без
кнопок, карточка профиля — новым сообщением ниже. Пришли из «Истекают» (кнопкой «⏱ Имя» или ссылкой) — «Отмена»
ведёт туда же (`return_to` в данных диалога), итог — тоже, пока в списке кто-то есть. Умолчания экрана (остаток — сохранить, «уведомить» — включён, чужой диалог
закрыт) ставит одна функция у всех путей открытия: нажатие из карточки, ссылка и кнопка уведомления; она же открывает
диалог (`bot/dialog.py`) — кнопки закрытого или чужого диалога отвечают как устаревшие, срок продлевает один раз.
Кнопка «⏱ Продлить» уведомления гасит его кнопки и открывает экран новым живым меню, «Отмена» — в «Истекают»; профиля
уже нет — слова об этом и главная.

Продление добавляет срок: новый вызов — новое продление. Ответа нет (нет в срок, оборвано, соединение закрылось) —
продлено ли, неизвестно: диалог не возвращается (повтор продлил бы второй раз), на месте экрана — цель, прочитанная
заново, с итогом «⚠️ …»: новый конец на ней виден. Отказ, который кнопка получает по устаревшему экрану (подписка
стала бессрочной, появился долг отсрочки), — всплывашка и свежий экран продления на месте; иной отказ оставляет экран
и диалог как были.

Чего бот не решает: какие сроки доступны (бессрочная — никакие, долг отсрочки отсекает короткие) — ответ
`subscription.extend_kinds`; можно ли продлить вообще — отказ `subscription.extend` с кодом (`forever`,
`unlimited`, `debt`), который раздел переводит в слова. Кому сказать о продлении — агент по аргументу `notify`.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import DEBT, FOREVER, KIND, UNLIMITED, Extended, KindLabel, Sub
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, errors, links, outcome, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, Menu, NoteCB, PeriodCB
from awgbot.bot.handlers.admin.profiles import common, expiring, notify
from awgbot.bot.keyboards.profiles import extend as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.profiles import extend as words
from awgbot.render.profiles import kinds as kinds_words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from awgbot.render.textfmt.base import profile_link

DAY: Final = 86400
KEEP: Final = "keep"
RETURN_TO: Final = "return_to"
EXPIRING: Final = "expiring"
# «∞» и срок короче долга — кнопки прежнего сообщения: сейчас таких на экране нет
FAILS: Final = {**common.GONE, FOREVER: Toast.stale, DEBT: Toast.stale, UNLIMITED: words.EXTEND_FOREVER_TOAST}
# подписка изменилась, пока экран висел: сроки на нём уже не те — после всплывашки свежий экран
CHANGED: Final = frozenset({DEBT, UNLIMITED})


def _sub(link: Link) -> Any:
    return link.of(subscription_api.Api, "subscription")


def _back_to(data: dict[str, Any]) -> Menu | None:
    """Куда ведёт «Отмена»: пришли из «Истекают» — туда, иначе в карточку."""
    return Menu(action=EXPIRING) if data.get(RETURN_TO) == EXPIRING else None


async def parts(link: Link, clock: Clock, port: Any, profile: int, *, keep: bool = True, notify_on: bool = True,
                back_to: Menu | None = None) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) экрана продления; профиля нет — отказ `no_profile` наружу."""
    return _compose(clock, port, profile, await _fetch(link, profile), keep=keep, notify_on=notify_on, back_to=back_to)


async def _fetch(link: Link, profile: int) -> list[Any]:
    """Профиль, подписка, доступные сроки и подписи видов — одной пачкой; профиля нет — отказ `no_profile` наружу."""
    sub_api = _sub(link)
    got: list[Any] = reads.batch_ok(await link.batch(
        link.of(users_api.Api, "users").get.call(profile), sub_api.get.call(profile),
        sub_api.extend_kinds.call(profile), sub_api.kinds.call()), NO_PROFILE)
    return got


def _compose(clock: Clock, port: Any, profile: int, got: list[Any], *, keep: bool, notify_on: bool,
             back_to: Menu | None) -> tuple[str, InlineKeyboardMarkup]:
    p: Profile = got[0]
    sub: Sub = got[1]
    offered: list[str] = got[2]
    kinds: list[KindLabel] = got[3]
    who = profile_link(p.name, profile, links.bot_name(port), admin=p.admin)
    back = back_to or ClientCB(action="open", client_id=profile)
    if sub.end_shown is None:
        return (words.extend_text(clock, who, end=None, expired=False, left_s=0, debt_days=0, keep=keep),
                kb.extend_forever_kb(profile))
    expired = sub.status == "expired" or int(sub.left_s) <= 0
    text = words.extend_text(clock, who, end=sub.end_shown, expired=expired, left_s=int(sub.left_s),
                             debt_days=int(sub.grace.debt_s) // DAY, keep=keep)
    allowed = set(offered)
    shown = [(str(k.kind), str(k.label)) for k in kinds if k.kind in allowed]
    return text, kb.extend_kb(profile, shown, keep=keep, has_remainder=not expired, back=back, notify=notify_on)


async def _defaults(state: FSMContext, profile: int, *, return_to: str | None = None) -> None:
    """Умолчания экрана продления: прежний диалог закрыт, остаток — сохранить, «уведомить» — включён; пришли из
    «Истекают» — «Отмена» и итог туда же."""
    await state.clear()
    await state.update_data({KEEP: True})
    await notify.reset_notify(state)
    if return_to is not None:
        await state.update_data({RETURN_TO: return_to})
    await dialog.opened(state, kb.EXTEND, profile)


async def _screen(ref: int, **ctx: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    """Вид `extend`: сюда — только по ссылке из «Истекают» и из уведомления, «Отмена» и итог — туда же. Профиля
    нет — экрана нет (вызывающий покажет главную)."""
    try:
        shown = await parts(ctx["link"], ctx["clock"], ctx.get("port"), ref, back_to=Menu(action=EXPIRING))
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        return None
    state: FSMContext | None = ctx.get("state")
    if state is not None:
        await _defaults(state, ref, return_to=EXPIRING)
    return shown


screens.register("extend", _screen, role=ADMIN)


async def on_extend(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    port: Any = None, **_: Any) -> None:
    """Экран продления из карточки и «⏱ Имя» из «Истекают» (`extend_exp` — «Отмена» и итог туда же): остаток —
    сохранить, «уведомить» — включён."""
    listed = callback_data.action == "extend_exp"
    try:
        shown = await parts(link, clock, port, callback_data.client_id,
                            back_to=Menu(action=EXPIRING) if listed else None)
    except RemoteError as e:
        await errors.refused(cb, e, FAILS)
        return
    await _defaults(state, callback_data.client_id, return_to=EXPIRING if listed else None)
    await show.edit(cb, db, *shown)
    await cb.answer()


async def _redraw(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, clock: Clock, port: Any, profile: int,
                  flip: Callable[[dict[str, Any]], tuple[bool, bool]]) -> None:
    """Тот же экран с новыми тумблерами: `flip` по данным живого диалога даёт (остаток, «уведомить»). Профиль читается
    до проверки диалога — пропал — всплывашка «профиля нет», а не ответ устаревшей кнопки."""
    try:
        got = await _fetch(link, profile)
    except RemoteError as e:
        await errors.refused(cb, e, FAILS)
        return
    data = await dialog.alive(state, kb.EXTEND, profile)
    keep, on = flip(data)
    await show.edit(cb, db, *_compose(clock, port, profile, got, keep=keep, notify_on=on, back_to=_back_to(data)))
    await cb.answer()
    await state.update_data({KEEP: keep, notify.KEY: on})


async def on_keep(cb: CallbackQuery, callback_data: PeriodCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  port: Any = None, **_: Any) -> None:
    keep = bool(callback_data.keep)
    await _redraw(cb, state, db, link, clock, port, callback_data.ref,
                  lambda data: (keep, bool(data.get(notify.KEY, True))))


async def on_toggle(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    port: Any = None, **_: Any) -> None:
    await _redraw(cb, state, db, link, clock, port, callback_data.client_id,
                  lambda data: (bool(data.get(KEEP, True)), not bool(data.get(notify.KEY, True))))


def _after(link: Link, clock: Clock, port: Any, n: int, listed: bool, data: dict[str, Any], place: Place, db: Db,
           state: FSMContext) -> Callable[[], Awaitable[tuple[str, InlineKeyboardMarkup] | None]]:
    """Цель после продления: из «Истекают» — туда же, пока в нём кто-то есть; иначе карточка."""
    async def target() -> tuple[str, InlineKeyboardMarkup] | None:
        shown = await expiring.parts(link, clock, port, place, empty=False) if listed else None
        return shown or await screens.render("cl", n, data, place=place, db=db, state=state, link=link, clock=clock,
                                             port=port)
    return target


async def _changed(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, clock: Clock, port: Any, n: int,
                   keep: bool, opened: dict[str, Any], said: str) -> None:
    """Подписка изменилась, пока экран висел: всплывашка и свежий экран с теми же тумблерами (диалог жив)."""
    await cb.answer(toast_cap(said), show_alert=True)
    try:
        got = await _fetch(link, n)
    except RemoteError as e:
        errors.note(e, errors.kind_of(e))        # всплывашка уже сказана — экран остаётся прежним
        return
    await show.edit(cb, db, *_compose(clock, port, n, got, keep=keep, notify_on=bool(opened.get(notify.KEY, True)),
                                      back_to=_back_to(opened)))


async def on_chosen(cb: CallbackQuery, callback_data: PeriodCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    port: Any = None, **data: Any) -> None:
    """Срок выбран — продление сразу: остаток — из колбэка, «уведомить» — из данных диалога; диалог закрывается до
    вызова агента — второе нажатие того же экрана (двойной тап) устарело, отказ агента оставляет его живым, неизвестный
    исход — закрытым."""
    n = callback_data.ref
    try:
        p = await common.profile(link, n)
    except RemoteError as e:
        await errors.refused(cb, e, FAILS)
        return
    opened = await dialog.claim(state, kb.EXTEND, n)
    listed = opened.get(RETURN_TO) == EXPIRING
    place = show.origin(cb)[1]
    ctx = dict(state=state, link=link, clock=clock, port=port)
    after = _after(link, clock, port, n, listed, data, place, db, state)
    try:
        done: Extended = await _sub(link).extend(n, callback_data.kind, bool(callback_data.keep),
                                                 bool(opened.get(notify.KEY, True)))
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            await dialog.settle(state, opened, {})
            await outcome.done_here(cb, db, after, data, note=errors.line(unsure), **ctx)
            return
        await dialog.reopen(state, opened, kb.EXTEND, n)
        code = errors.why(e)
        if code in CHANGED:
            await _changed(cb, state, db, link, clock, port, n, bool(callback_data.keep), opened, FAILS[str(code)])
            return
        await errors.refused(cb, e, {**FAILS, KIND: kinds_words.unknown(callback_data.kind)})
        return
    except BaseException:
        await dialog.reopen(state, opened, kb.EXTEND, n)
        raise
    await state.clear()
    who = profile_link(p.name, n, links.bot_name(port), admin=p.admin)
    credit = done.credit
    note = words.extended_note(clock, who, callback_data.kind, done.end, credit_kind=credit.kind,
                               reason=credit.reason, before=int(credit.before), after=int(credit.after))
    await outcome.done_anew(cb, db, note, after, data, toast=words.extended_toast(clock, done.end), **ctx)


async def on_note(cb: CallbackQuery, callback_data: NoteCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  port: Any = None, **data: Any) -> None:
    """«⏱ Продлить» уведомления: его кнопки гаснут, экран продления — новым живым меню, «Отмена» и итог — в
    «Истекают». Профиля нет — всплывашка и главная. Экран собирается раньше: иной отказ оставляет уведомление с
    кнопкой — повтор нажатия возможен."""
    n = callback_data.ref
    bot, place, mid = show.origin(cb)
    try:
        shown: tuple[str, InlineKeyboardMarkup] | None = await parts(link, clock, port, n,
                                                                     back_to=Menu(action=EXPIRING))
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        shown = None
    await show.dim(bot, place.chat, mid)
    if shown is None:
        await state.clear()
        await cb.answer(common.GONE[NO_PROFILE], show_alert=True)
        shown = await screens.render("main", 0, data, place=place, db=db, state=state, link=link, clock=clock,
                                     port=port)
    else:
        await _defaults(state, n, return_to=EXPIRING)
        await cb.answer()
    if shown is not None:
        await show.send_menu_to(bot, db, place, *shown, keep=mid)


def make_router() -> Router:
    router = Router(name="admin.profiles.extend")
    router.callback_query(ClientCB.filter(F.action.in_(("extend", "extend_exp"))))(on_extend)
    router.callback_query(ClientCB.filter(F.action == "ntf_extend"))(on_toggle)
    router.callback_query(NoteCB.filter(F.kind == "extend"))(on_note)
    router.callback_query(PeriodCB.filter((F.ctx == kb.EXTEND) & (F.kind == "keep_tgl")))(on_keep)
    # тумблер остатка, отвергнутый своим обработчиком (диалог закрыт), не должен попасть в срок
    router.callback_query(PeriodCB.filter((F.ctx == kb.EXTEND) & (F.kind != "keep_tgl")))(on_chosen)
    return router


__all__ = ["make_router", "parts"]
