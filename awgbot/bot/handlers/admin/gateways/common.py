"""common.py — общее экранов шлюзов: панель, открыть экран шлюза, шлюза или профиля больше нет, отказ действия,
ответ шлюза, без которого экран всё равно открывается."""
from __future__ import annotations

import ipaddress
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Final

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.agent.gw.lan import api as lan_api
from awgbot.agent.gw.lan.model import Router, Seat
from awgbot.agent.slots.model import NO_SLOT
from awgbot.bot import errors, outcome, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.keyboards.bar import bar
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import Db
from awgbot.bot.tg import answers
from awgbot.proto.errors import RemoteError
from awgbot.render.textfmt.atoms import Toast

LIST: Final = (kb.LIST_KIND, 0)
# отказы, после которых экран всё равно рисуется: до шлюза не достучались, он не признал нажавшего
# администратором, служба хоста его или сервера молчит
_AWAY: Final = frozenset({"gateway", "gateway_line", "gateway_denied", "timeout", "host", "host_busy"})
NO_DEVICE: Final = Toast.no_slot_device    # у слота нет устройства: имени не задать
# с: чтение шлюзу со службой его хоста (`time="script"`, `"apply"`) — рядом с пачкой; зависший шлюз экран не держит
SLOW_READ: Final = 5.0


def under(gateways: bool = True, *, at_root: bool = False) -> InlineKeyboardMarkup:
    got = bar(ADMIN, "gateways", gateways=gateways, at_root=at_root)
    assert got is not None
    return got


def far(got: Any) -> Any:
    """Ответ чтения, без которого экран открывается; не узнать — `None`, иной отказ — наружу."""
    if not isinstance(got, RemoteError):
        return got
    kind = errors.kind_of(got)
    if gone(got) or (kind not in _AWAY and got.name != "limit"):        # `limit` — ответ шлюза не поместился в канал
        raise got
    errors.note(got, kind)
    return None


def seat_in(seats: Sequence[Seat] | None, net: str) -> str:
    """Адрес шлюза в подсети `net`; нет или не узнать — пусто."""
    want = ipaddress.IPv4Network(net)
    return next((str(s.addr) for s in seats or () if ipaddress.IPv4Address(str(s.addr)) in want), "")


async def standing(link: Link, slot: int) -> Router | None:
    """Что о своей локальной сети говорит шлюз; не ответил в срок — `None`."""
    got: Router | None = far(await reads.tried(link.of(lan_api.Api, "gw.lan", to=slot).router(), limit=SLOW_READ))
    return got


def gone(e: BaseException) -> bool:
    """Шлюз сняли: слота нет — ни у операции сервера, ни у вызова шлюзу."""
    return errors.why(e) == NO_SLOT or (isinstance(e, RemoteError) and e.name == "unavailable"
                                        and e.data.get("via") == errors.GATEWAY and e.data.get("why") == NO_SLOT)


async def lost(cb: CallbackQuery, db: Db, e: RemoteError, state: FSMContext, data: Mapping[str, Any]) -> None:
    """Отказ нажатия по шлюзу: шлюза нет — диалог закрыт, на месте экрана — список шлюзов, и это сказано; иной отказ —
    наружу, его скажет вход. `data` — данные обновления как есть, с `link`."""
    if not gone(e):
        raise e
    await state.clear()
    await outcome.done_here(cb, db, LIST, data, fail=Toast.no_slot, state=state)


async def refused(cb: CallbackQuery, db: Db, state: FSMContext, data: Mapping[str, Any], e: RemoteError,
                  target: outcome.Target, said: str | None = None, *, trace: bool = False, close: bool = True) -> bool:
    """Отказ действия над шлюзом — на экране `target`. Исход неизвестен — так и сказано, «не вышло» не говорится; шлюза
    нет — список шлюзов (`lost`); прочее — слова раздела `said`. Диалог закрыт; `False` — слов нет, ничего не тронуто:
    отказ решает вызывающий. `trace` — слова остаются и следом, когда экрана не собрать; `close=False` — своего диалога
    у нажатия нет, открытый рядом не закрывается. `data` — данные обновления как есть, с `link`."""
    if gone(e):
        await lost(cb, db, e, state, data)
        return True
    unsure = errors.unsure(e)
    if unsure is not None:
        errors.note(e, unsure)
        said = errors.said(unsure)
    if not said:
        return False
    if close:
        await state.clear()
    await outcome.done_here(cb, db, target, data, fail=said, trace=said if trace else "", state=state)
    return True


async def no_profile(cb: CallbackQuery, db: Db, target: outcome.Target, data: Mapping[str, Any], state: FSMContext,
                     **extra: Any) -> None:
    """Профиля, по которому нажали, уже нет: диалог закрыт, экран `target` перечитан, и это сказано."""
    await state.clear()
    await outcome.done_here(cb, db, target, data, fail=Toast.no_profile, state=state, **extra)


async def lost_typed(message: Message, db: Db, state: FSMContext, ctx: Mapping[str, Any]) -> None:
    """Шлюз сняли, пока шёл ввод: диалог закрыт, на месте приглашения — список шлюзов, и это сказано."""
    await state.clear()
    await show.back_to_context(message, db, {"ctx_kind": kb.LIST_KIND}, fail=Toast.no_slot, state=state, **ctx)


async def opened(cb: CallbackQuery, db: Db, state: FSMContext, data: Mapping[str, Any],
                 build: Callable[[], Awaitable[screens.Parts]]) -> None:
    """Экран шлюза на месте нажатого; открытый ввод закрывается после чтений: отказ его не трогает. Пока шло чтение
    (живой замер — до полутора минут), человек нажал или написал другое — экран, с которого он ушёл, не рисуется и ввода
    не закрывает."""
    try:
        parts = await build()
    except RemoteError as e:
        await lost(cb, db, e, state, data)
        return
    if not answers.latest(cb):
        await cb.answer()
        return
    await state.clear()
    await show.edit_nav(cb, db, *parts)
    await cb.answer()


__all__ = ["LIST", "NO_DEVICE", "SLOW_READ", "far", "gone", "lost", "lost_typed", "no_profile", "opened", "refused",
           "seat_in", "standing", "under"]
