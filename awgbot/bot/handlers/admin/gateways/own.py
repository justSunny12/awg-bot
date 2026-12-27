"""own.py — свои домены VPN за шлюзом: добавить «в туннель» и «напрямую» вводом слоем, убрать кнопкой строки.

Список один на все шлюзы сервера: правку исполняет агент шлюза, и она уходит остальным. Поэтому второй раз она не
уходит: ввод берёт свой диалог, «убрать» — нажатое сообщение, до вызова. Правка идёт долго (помощник шлюза, сверка,
отправка серверу) — ответ на нажатие тем временем даёт сторож входа, а исход ложится подсветкой или слоем.

Введённое делится пробелами, запятыми, точками с запятой и строками, повторы — прочь; пустоту, число и длину проверяет
бот по объявлению договора, форму домена — агент: не домен приходит исходом строки, а не отказом. Уже бывшее в списке —
не беда: подсвечено вместе с добавленным, и ввод закрыт. Правка прошла, а итог по доменам не прочитан или набор адресов
не перестроен — сказано, а не «добавлено».

«убрать» несёт номер и метку домена: список с показа сдвинулся — ничего не убираем наугад, говорим, что он изменился.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Final, get_type_hints

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.gw.own import api as own_api
from awgbot.agent.gw.own.model import NO_HELPER, NOT_WRITTEN, Cmd, Domains, Edited, Item
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.gateways import entry
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import domains as owned
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.settings import section
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import most
from awgbot.render.gateways import domains as dw
from awgbot.render.textfmt.atoms import Toast

# `busy{why}` правки: идёт задание помощника своих списков (договор `gw.own.edit`)
JOB: Final = "job"
_SPLIT: Final = re.compile(r"[\s,;]+")


MOST: Final = most(Domains)              # доменов за раз
LONGEST: Final = most(get_type_hints(Item, include_extras=True)["domain"])   # знаков в домене


def _own(link: Link, slot: int) -> Any:
    return link.of(own_api.Api, "gw.own", to=slot)


def _why(e: RemoteError) -> tuple[str, str, str] | None:
    """Отказ правки со словами: (код, поломка, текст системы); прочие — `None`, их скажет вход."""
    code = e.data.get("why")
    if e.name == "busy" and code == JOB:
        return "busy", "", ""
    if e.name == "failed" and code in (NO_HELPER, NOT_WRITTEN):
        return str(code), str(e.data.get("broken") or ""), str(e.data.get("detail") or "")
    return None


# ── ввод ─────────────────────────────────────────────────────────────────────
async def _slot(link: Link, slot: int) -> Slot:
    """Приглашению читать нечего, кроме того, что шлюз ещё есть."""
    got: Slot = await link.of(slots_api.Api, "slots").get(slot)
    return got


def _domains(text: str) -> tuple[str, ...]:
    got = tuple(dict.fromkeys(w for w in _SPLIT.split(text) if w))
    if not got:
        raise section.Bad(dw.EMPTY)
    if len(got) > MOST:
        raise section.Bad(dw.too_many(MOST, len(got)))
    if any(len(w) > LONGEST for w in got):
        raise section.Bad(dw.too_long(LONGEST))
    return got


def _taken(kind: str, done: Edited) -> section.Marks:
    """Подсвечены строки того, что теперь в списке, и счёт, если он сменился; не принятое названо поимённо, ввод жив."""
    grew = any(r.outcome == "added" for r in done.results)
    marks = (*((dw.OWN,) if grew else ()), *(dw.row(kind, str(r.domain)) for r in done.results
                                             if r.outcome in ("added", "present"))) or None
    if any(r.outcome not in ("added", "present") for r in done.results):
        rows = [dw.result(str(r.domain), str(r.outcome)) for r in done.results if r.outcome != "added"]
        raise section.Partly(dw.partly(done.unread), rows, title=dw.snap_title(kind), marks=marks)
    if done.unread:
        raise section.Shut(dw.UNREAD)
    if done.unfilled:
        raise section.Shut(dw.UNFILLED)
    return marks


def _put(cmd: Cmd, kind: str) -> Any:
    async def put(link: Link, slot: int, got: tuple[str, ...]) -> section.Marks:
        return _taken(kind, await _own(link, slot).edit(cmd, got))
    return put


def _refused(e: RemoteError) -> str | None:
    why = _why(e)
    return None if why is None else dw.not_added(dw.reason(*why))


def _ask(kind: str) -> Callable[[Slot], section.Blocks]:
    return lambda _slot: dw.ask(kind)


# прячется только нажатое «➕»: второе ведёт в другой список
_FIELDS: Final[tuple[tuple[str, Cmd, str, str], ...]] = ((kb.IN_TUNNEL, "add", "vpn", dw.ADD_TUNNEL),
                                                         (kb.IN_DIRECT, "ru", "ru", dw.ADD_DIRECT))
for _name, _cmd, _kind, _hide in _FIELDS:
    entry.declare(entry.Entry(_name, kb.VPN_KIND, kb.VPN, dw.OWN, _slot, _ask(_kind), _domains, _put(_cmd, _kind),
                              _refused, hide=_hide))


# ── «убрать» ─────────────────────────────────────────────────────────────────
async def _remove(cb: CallbackQuery, db: Db, state: FSMContext, link: Link, slot: int, val: str,
                  data: dict[str, Any]) -> None:
    target, ctx = (kb.VPN_KIND, slot), dict(data, link=link)
    own = _own(link, slot)
    try:
        listed = owned.ordered(await own.items())
    except RemoteError as e:
        await common.lost(cb, db, e, state, ctx)
        return
    n, mark = owned.removing(val)
    if not 0 <= n < len(listed) or owned.tag(listed[n]) != mark:
        await outcome.done_here(cb, db, target, data, fail=Toast.list_changed, state=state, link=link)
        return
    gone = str(listed[n].domain)
    try:
        done: Edited = await own.edit("del", (gone,))
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is not None:                   # правка могла и пройти: «не убран» было бы неправдой
            errors.note(e, unsure)
            await outcome.done_here(cb, db, target, data, fail=errors.said(unsure), state=state, link=link)
            return
        if common.gone(e):
            await common.lost(cb, db, e, state, ctx)
            return
        why = _why(e)
        if why is None:
            raise
        await outcome.done_here(cb, db, target, data, fail=dw.not_removed(gone, dw.reason(*why)), state=state, link=link)
        return
    if any(r.outcome == "absent" for r in done.results):
        await outcome.done_here(cb, db, target, data, fail=Toast.list_changed, state=state, link=link)
        return
    said = dw.removed_unread(gone) if done.unread else dw.removed_unfilled(gone) if done.unfilled else dw.removed(gone)
    await outcome.done_here(cb, db, target, data, toast=said, alert=done.unread or done.unfilled, mark=dw.OWN,
                            state=state, link=link)


async def on_remove(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link,
                    **data: Any) -> None:
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            await _remove(cb, db, state, link, callback_data.slot, callback_data.val, data)
    except dialog.Taken:
        await cb.answer()                        # правка уже идёт: её исход ляжет на экран


def make_router() -> Router:
    router = Router(name="admin.gateways.own")
    router.callback_query(GwSlotCB.filter(F.action == owned.DEL))(on_remove)
    return router


__all__ = ["make_router"]
