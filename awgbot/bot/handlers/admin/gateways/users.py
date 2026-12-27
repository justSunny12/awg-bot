"""users.py — «👥 Кому доступен РФ-доступ»: профили владельцев с разрешением каждого, «разрешить» / «запретить» у строки
и «всем» под списком.

Касание действует сразу — `routing.grants_put` одного профиля; кнопка несёт, чего хотят, поэтому повтор безвреден
(перезапись), и тумблером «туда-обратно» она не служит. Экран перечитывается на той же странице, исход — всплывашкой, а
опоздавший — подсветкой строки. Слово человеку уходит не отсюда: его шлёт агент итогом, через минуту после последнего
касания.

Агент пропускает пропавший профиль молча: «менять нечего» и «профиля нет» различаются разрешением, прочитанным до
записи, — сменилось бы, а агент не назвал его сменившимся, значит, профиля больше нет. «Всем» — одной записью по всем
профилям списка, а больше, чем берёт набор договора, — пачками: следующая отказала — сказано, что записано не всё.

«Запретить всем» спрашивает: разрешения снимаются разом, а кому они были выданы, нигде не остаётся. «да» берёт вопрос до
записи: второе касание — устаревшая кнопка. Запрещать уже некому (список успел смениться) — без вопроса.

Администратора в списке нет: ему доступ разрешён всегда. Порядок — как у списка профилей. Включён ли доступ — ключ
настройки: самопроверка обвязки экрану не нужна; выключен — одна строка без действий. Кнопки 4.2.0 с отметками и
«✅ Применить» — устаревшие.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import ENABLED
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, ProfileSet
from awgbot.bot import dialog, errors, outcome, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.gateways import users as keys
from awgbot.bot.settings import section, values
from awgbot.bot.settings.values import Values
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import most
from awgbot.render.gateways import users as words
from awgbot.render.settings import terms
from awgbot.render.textfmt.atoms import Toast

MOST: Final = most(ProfileSet)           # профилей в одной записи
# действия 4.2.0 у корня доступа: отметить профиль, отметить всех, применить отмеченное
OLD: Final = frozenset({"allow", "allow_all", "allow_apply"})
TARGET: Final = (keys.KIND, 0)
DENY: Final = "gw_rf_deny"               # вид диалога вопроса «Запретить всем?»


@dataclass(frozen=True)
class Row:
    profile: int
    name: str
    allowed: bool


@dataclass(frozen=True)
class Seen:
    """`you` — у администратора разрешение без выдачи (его профиль есть)."""
    on: bool
    rows: list[Row]
    you: bool


def _routing(link: Link) -> Any:
    return link.of(routing_api.Api, "routing")


async def _seen(link: Link) -> Seen:
    users = link.of(users_api.Api, "users")
    got = await link.batch(users.list.call("name", 0, reads.PAGE), _routing(link).grants.call(), values.call(link, ENABLED))
    first, grants, stored = reads.batch_ok(got, "")
    if not Values(stored).on(ENABLED):
        return Seen(False, [], False)
    given = {int(g.profile): g for g in grants if not g.implied}
    rows: list[Row] = []
    async for page in reads.pages(lambda after: users.list("name", after, reads.PAGE), first):
        rows += [Row(int(p.id), str(p.name), bool(given[int(p.id)].allowed)) for p in page.items
                 if p.kind == "owner" and not p.admin and int(p.id) in given]
    return Seen(True, rows, any(g.implied for g in grants))


def _parts(s: Seen, gateways: bool, page: int) -> screens.Parts:
    steps, under = kb.path(gateways), common.under(gateways)
    if not s.on:
        return terms.page(steps, words.TITLE, (), lead=words.OFF_LINE), under
    if not s.rows:
        return terms.page(steps, words.TITLE, (), lead=words.NOBODY, tail=keys.add()), under
    chunk, cur, total = paging.cut(s.rows, page, paging.ROWS, paging.ROWS)
    rows = [(words.cell(r.name), words.state(r.allowed, keys.verb(r.profile, r.allowed))) for r in chunk]
    allowed = sum(r.allowed for r in s.rows)
    tail = keys.turns(cur, total) + keys.every(allowed < len(s.rows), allowed > 0)
    return terms.page(steps, words.TITLE, rows, lead=words.YOU if s.you else "", tail=tail), under


section.declare(section.Section(kb.USERS, keys.KIND, _seen, _parts, page=kb.USERS))


# ── касания ──────────────────────────────────────────────────────────────────
def _profile(key: str) -> int | None:
    """Номер профиля из данных кнопки; не номер — `None`."""
    return int(key) if key.isdigit() and int(key) >= 1 else None


async def _one(cb: CallbackQuery, n: int, on: bool, state: FSMContext, db: Db, link: Link, data: Mapping[str, Any]) -> None:
    rt = _routing(link)
    try:
        profile, grant = reads.batch_ok(await link.batch(link.of(users_api.Api, "users").get.call(n), rt.grant.call(n)),
                                        NO_PROFILE)
        changed = await rt.grants_put([n], on)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        await common.no_profile(cb, db, TARGET, data, state, link=link)
        return
    if n not in {int(p) for p in changed.profiles} and bool(grant.allowed) != on:
        await common.no_profile(cb, db, TARGET, data, state, link=link)      # пропал между чтением и записью
        return
    await state.clear()
    toast = words.said(str(profile.name), on)
    await outcome.done_here(cb, db, TARGET, data, toast=toast, mark=words.cell(str(profile.name)), trace=terms.plain(toast),
                            state=state, link=link)


async def _every(cb: CallbackQuery, on: bool, state: FSMContext, db: Db, link: Link, data: Mapping[str, Any]) -> None:
    ids = [r.profile for r in (await _seen(link)).rows]
    for at in range(0, len(ids), MOST):
        try:
            await _routing(link).grants_put(ids[at:at + MOST], on)
        except RemoteError as e:
            if not at:
                raise
            errors.note(e, errors.kind_of(e))     # первые пачки записаны: экран перечитан, итог — правдой
            await state.clear()
            await outcome.done_here(cb, db, TARGET, data, fail=words.partly(on, at, len(ids)), state=state, link=link)
            return
    await state.clear()
    toast = words.said_all(on)
    await outcome.done_here(cb, db, TARGET, data, toast=toast, trace=toast, state=state, link=link)


async def _ask_deny(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, data: Mapping[str, Any]) -> None:
    allowed = sum(r.allowed for r in (await _seen(link)).rows)
    if not allowed:
        await _every(cb, False, state, db, link, data)
        return
    await state.clear()
    await dialog.opened(state, DENY)
    await show.over(cb, db, *TARGET, (*words.ask_deny(allowed), keys.ask_deny()), data, link=link, state=state)
    await cb.answer()


async def on_deny_all(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    async with dialog.acting(state, DENY):
        await _every(cb, False, state, db, link, data)


async def on_do(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Своё действие раздела: профилю или всем — то, что несёт кнопка; иное (кнопки отметок прежних выпусков) устарело."""
    on, key = kb.WANTED.get(callback_data.val), callback_data.key
    n = _profile(key)
    if on is None or (n is None and key != keys.EVERY):
        await errors.tell(cb, Toast.stale)
        return
    if n is None and not on:
        await _ask_deny(cb, state, db, link, data)
    elif n is None:
        await _every(cb, on, state, db, link, data)
    else:
        await _one(cb, n, on, state, db, link, data)


async def on_old(cb: CallbackQuery, **_: Any) -> None:
    """Отметка или «✅ Применить» сообщения 4.2.0: отметок больше нет, ничего не меняем."""
    await errors.tell(cb, Toast.stale)


def make_router() -> Router:
    router = Router(name="admin.gateways.users")
    mine = (F.sec == kb.USERS) & (F.act == "do")
    router.callback_query(SetCB.filter(mine & (F.key == keys.DENY_ALL)))(on_deny_all)
    router.callback_query(SetCB.filter(mine & (F.key != keys.DENY_ALL)))(on_do)
    router.callback_query(SetCB.filter((F.sec == kb.ROOT) & (F.act == "do") & F.key.in_(OLD)))(on_old)
    return router


__all__ = ["make_router"]
