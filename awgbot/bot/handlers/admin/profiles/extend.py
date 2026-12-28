"""extend.py — «продлить» у администратора: слой над экраном, где нажали, — карточкой, «🟡» списка или главной; из
уведомления — над карточкой, новым меню внизу. «Отмена» и итог — на том же экране; список, в котором больше никто не
истекает, уступает карточке.

Срок срабатывает сразу, тумблеры — остаток и «уведомить»: остаток — в данных кнопок, «уведомить» и хозяин слоя — в данных
диалога (`bot/dialog.py`). Кнопки закрытого или чужого слоя — устаревшие, срок продлевает один раз.

Продление добавляет срок: новый вызов — новое продление. Ответа нет (нет в срок, оборвано, соединение закрылось) —
продлено ли, неизвестно: диалог не возвращается (повтор продлил бы второй раз), на экране, прочитанном заново, — отказ, а
новый конец на нём виден. Отказ по устаревшему слою (подписка стала бессрочной, появился долг отсрочки) — окном, слой —
свежий; иной отказ оставляет слой и диалог как были.

Чего бот не решает: какие сроки доступны (бессрочная — никакие, долг отсрочки отсекает короткие) — `extend_kinds`;
можно ли продлить вообще — отказ `extend` с кодом, который раздел переводит в слова. Кому сказать — агент по `notify`.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import DEBT, FOREVER, KIND, UNLIMITED, Extended, KindLabel, Sub
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, errors, outcome, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, NoteCB, PeriodCB
from awgbot.bot.handlers.admin.profiles import common, expiring, notify
from awgbot.bot.keyboards.profiles import extend as kb
from awgbot.bot.keyboards.profiles.roster import EXPIRING
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.place import Place
from awgbot.bot.profiles import card
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.profiles import terms
from awgbot.render.profiles import extend as words
from awgbot.render.profiles import kinds as kinds_words
from awgbot.render.textfmt.atoms import Toast, is_long, toast_cap

DAY: Final = 86400
HOST: Final = "host"                    # экран под слоем — в данных диалога
# «∞» и срок короче долга — кнопки прежнего сообщения: сейчас таких на экране нет
FAILS: Final = {**common.GONE, FOREVER: Toast.stale, DEBT: Toast.stale, UNLIMITED: words.EXTEND_FOREVER_TOAST}
# подписка изменилась, пока слой висел: сроки на нём уже не те — после окна свежий слой
CHANGED: Final = frozenset({DEBT, UNLIMITED})


def _sub(link: Link) -> Any:
    return link.of(subscription_api.Api, "subscription")


@dataclass(frozen=True)
class Read:
    p: Profile
    sub: Sub
    offered: list[str]
    kinds: list[KindLabel]
    host: screens.Parts | None           # карточка, прочитанная той же пачкой; другой экран собирает показ


async def _read(cb: CallbackQuery, host: str, n: int, state: FSMContext, db: Db, link: Link, clock: Clock,
                data: dict[str, Any]) -> Read | None:
    """Подписка и сроки; профиля нет — всплывашка и `None`."""
    sub_api = _sub(link)
    more = [sub_api.extend_kinds.call(n), sub_api.kinds.call()]
    if host == CARD:
        s = await card.pressed(cb, n, state, db, link, clock, data, *more)
        return None if s is None else Read(s.p, s.sub, s.more[0], s.more[1], card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    try:
        p, sub, offered, kinds = reads.batch_ok(await link.batch(
            link.of(users_api.Api, "users").get.call(n), sub_api.get.call(n), *more), NO_PROFILE)
    except RemoteError as e:
        await errors.refused(cb, e, FAILS)
        return None
    return Read(p, sub, offered, kinds, None)


async def _show(cb: CallbackQuery, host: str, r: Read, state: FSMContext, db: Db, link: Link, clock: Clock,
                data: dict[str, Any], *, keep: bool, on: bool) -> None:
    """Слой продления над `host`."""
    n, sub = int(r.p.id), r.sub
    if sub.end_shown is None:
        layer = (words.forever(r.p.name), kb.forever(n, host))
    else:
        expired = sub.status == "expired" or int(sub.left_s) <= 0
        allowed = set(r.offered)
        layer = (words.ask(clock, r.p.name, end=sub.end_shown, expired=expired, left_s=int(sub.left_s),
                           debt_days=int(sub.grace.debt_s) // DAY, keep=keep),
                 kb.rows(n, host, [(str(k.kind), str(k.label)) for k in r.kinds if k.kind in allowed], keep=keep,
                         has_remainder=not expired, notify=on))
    await show.over(cb, db, host, kb.host_ref(host, n), layer, data, r.host, state=state, link=link, clock=clock)


async def _open(cb: CallbackQuery, host: str, n: int, state: FSMContext, db: Db, link: Link, clock: Clock,
                data: dict[str, Any]) -> None:
    """Умолчания слоя: остаток — сохранить, «уведомить» — включён."""
    r = await _read(cb, host, n, state, db, link, clock, data)
    if r is None:
        return
    await state.clear()
    await notify.reset_notify(state)
    await state.update_data({HOST: host})
    await dialog.opened(state, kb.EXTEND, n)
    await _show(cb, host, r, state, db, link, clock, data, keep=True, on=True)
    await cb.answer()


async def on_extend(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    await _open(cb, kb.HOSTS[callback_data.action], callback_data.client_id, state, db, link, clock, data)


async def on_note(cb: CallbackQuery, callback_data: NoteCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    """«⏱ Продлить» уведомления: слой над карточкой — новым живым меню, уведомление остаётся с кнопкой."""
    await _open(cb, CARD, callback_data.ref, state, db, link, clock, data)


async def _redraw(cb: CallbackQuery, n: int, state: FSMContext, db: Db, link: Link, clock: Clock, data: dict[str, Any],
                  *, keep: bool | None = None) -> None:
    """Тот же слой после тумблера: остатка (`keep`) или «уведомить» (`None`). Проверка диалога — первой: что читать под
    слоем, помнит он."""
    memo = await dialog.alive(state, kb.EXTEND, n)
    host = str(memo.get(HOST) or CARD)
    r = await _read(cb, host, n, state, db, link, clock, data)
    if r is None:
        return
    if keep is None:
        on, keep = await notify.flipped(state, kb.EXTEND, n), bool(memo.get(kb.KEEP, True))
    else:
        on = notify.of(await dialog.alive(state, kb.EXTEND, n))         # слой мог закрыться, пока читали
        await state.update_data({kb.KEEP: keep})
    await _show(cb, host, r, state, db, link, clock, data, keep=keep, on=on)
    await cb.answer()


async def on_keep(cb: CallbackQuery, callback_data: PeriodCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    await _redraw(cb, callback_data.ref, state, db, link, clock, data, keep=bool(callback_data.keep))


async def on_toggle(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    await _redraw(cb, callback_data.client_id, state, db, link, clock, data)


def _after(host: str, n: int, place: Place, link: Link, data: dict[str, Any],
           **ctx: Any) -> Callable[[], Awaitable[screens.Parts | None]]:
    """Экран после продления: тот, где нажали; «🟡», в котором никого не осталось, — карточка."""
    async def target() -> screens.Parts | None:
        shown = await expiring.parts(link, place, gateways=gateways_of(data), empty=False) if host == EXPIRING else None
        kind = CARD if host == EXPIRING else host
        return shown or await screens.render(kind, kb.host_ref(kind, n), data, place=place, link=link, **ctx)
    return target


async def _changed(cb: CallbackQuery, host: str, n: int, state: FSMContext, db: Db, link: Link, clock: Clock,
                   data: dict[str, Any], said: str, *, keep: bool, on: bool) -> None:
    """Подписка изменилась, пока слой висел: окно и свежий слой с теми же тумблерами (диалог жив)."""
    await cb.answer(toast_cap(said), show_alert=True)
    r = await _read(cb, host, n, state, db, link, clock, data)
    if r is not None:
        await _show(cb, host, r, state, db, link, clock, data, keep=keep, on=on)


async def on_chosen(cb: CallbackQuery, callback_data: PeriodCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    """Срок выбран — продление сразу: остаток — из кнопки, «уведомить» — из данных диалога; диалог закрывается до вызова
    агента, отказ оставляет его живым, неизвестный исход — закрытым."""
    n, keep = callback_data.ref, bool(callback_data.keep)
    try:
        p = await common.profile(link, n)
    except RemoteError as e:
        await errors.refused(cb, e, FAILS)
        return
    opened = await dialog.claim(state, kb.EXTEND, n)
    host, on = str(opened.get(HOST) or CARD), notify.of(opened)
    ctx: dict[str, Any] = dict(state=state, link=link, clock=clock)
    after = _after(host, n, show.origin(cb)[1], link, data, db=db, state=state, clock=clock)
    try:
        done: Extended = await _sub(link).extend(n, callback_data.kind, keep, on)
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            await dialog.settle(state, opened, {})
            await outcome.done_here(cb, db, after, data, fail=errors.said(unsure), **ctx)
            return
        await dialog.reopen(state, opened, kb.EXTEND, n)
        code = errors.why(e)
        if code in CHANGED:
            await _changed(cb, host, n, state, db, link, clock, data, FAILS[str(code)], keep=keep, on=on)
            return
        await errors.refused(cb, e, {**FAILS, KIND: kinds_words.unknown(callback_data.kind)})
        return
    except BaseException:
        await dialog.reopen(state, opened, kb.EXTEND, n)
        raise
    await state.clear()
    credit = done.credit
    said = words.extended_toast(clock, p.name, callback_data.kind, done.end, credit_kind=credit.kind, reason=credit.reason,
                                before=int(credit.before), after=int(credit.after))
    await outcome.done_here(cb, db, after, data, toast=toast_cap(said), alert=is_long(said), mark=terms.SUB, **ctx)


def make_router() -> Router:
    router = Router(name="admin.profiles.extend")
    router.callback_query(ClientCB.filter(F.action.in_(frozenset(kb.HOSTS))))(on_extend)
    router.callback_query(ClientCB.filter(F.action == kb.TOGGLE))(on_toggle)
    router.callback_query(NoteCB.filter(F.kind == kb.EXTEND))(on_note)
    router.callback_query(PeriodCB.filter((F.ctx == kb.EXTEND) & (F.kind == kb.KEEP_TOGGLE)))(on_keep)
    # тумблер остатка, отвергнутый своим обработчиком (диалог закрыт), не должен попасть в срок
    router.callback_query(PeriodCB.filter((F.ctx == kb.EXTEND) & (F.kind != kb.KEEP_TOGGLE)))(on_chosen)
    return router


__all__ = ["make_router"]
