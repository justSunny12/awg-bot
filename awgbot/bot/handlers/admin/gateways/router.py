"""router.py — «🛜 Настройка роутера»: подсеть и адрес шлюза, вкладки MikroTik и OpenWrt, под экраном — команды.

Команды — обычным сообщением под живым меню: их копируют блоком кода, а богатому сообщению он не по силам. Сообщение
служебное: следующая вкладка или экран его убирают. Экран без команд не бывает, поэтому в реестре его нет — показывают
его нажатие и включение VPN за шлюзом (`issue`).

Подсеть знает сервер — она есть и без связи; в командах — первая, и при нескольких так и сказано. Адрес шлюза в
локальной сети знает только шлюз: спрашивается рядом с чтением сервера и с пределом — зависший шлюз экран не держит. Не
узнан — в командах заглушка, а строка говорит, что адрес неизвестен, что шлюз ещё применяет настройки (не ответил в срок,
а документ у него не последний: так сразу после включения) или что связи нет. Шлюз другой линии выпусков не
спрашивается: команды с заглушкой и слова «сначала обнови». Кнопка без вкладки (с экрана VPN за шлюзом, с прежнего
выпуска) открывает MikroTik.
"""
from __future__ import annotations

import asyncio
import ipaddress
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.gw.lan import api as lan_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT, Slot
from awgbot.bot import errors, outcome, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import router as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.gateways import router as words
from awgbot.render.gateways import terms


@dataclass(frozen=True)
class Seen:
    """`addr` — адрес шлюза (`None` — не узнан); `linked` — шлюз ответил или адрес пришёл с вкладкой;
    `applying` — не ответил, потому что применяет настройки."""
    slot: Slot
    nets: Sequence[str]
    addr: str | None
    linked: bool
    applying: bool = False


async def _applying(link: Link, slot: int, got: Any) -> bool:
    """Шлюз на связи, но в срок не ответил, и нынешний документ ещё не применил; не узнать — «нет»."""
    if not isinstance(got, RemoteError) or errors.kind_of(got) != "timeout":
        return False
    cfg = common.far(await reads.tried(link.of(slots_api.Api, "slots").cfg(slot), limit=common.SLOW_READ))
    return cfg is not None and not cfg.failed and (bool(cfg.due) or cfg.gen_gateway not in (None, cfg.gen))


async def _seen(link: Link, slot: int, addr: str | None) -> Seen:
    slots = link.of(slots_api.Api, "slots")
    here = link.batch(slots.get.call(slot), slots.lan.call(slot))
    if addr is not None:
        row, lan = reads.batch_ok(await here, NO_SLOT)
        return Seen(row, [str(n) for n in lan.nets], addr if row.usable else None, row.usable)
    got, there = await asyncio.gather(here, reads.tried(link.of(lan_api.Api, "gw.lan", to=slot).router(),
                                                        limit=common.SLOW_READ))
    row, lan = reads.batch_ok(got, NO_SLOT)
    far = common.far(there) if row.usable else None
    applying = row.usable and far is None and await _applying(link, slot, there)
    return Seen(row, [str(n) for n in lan.nets], None if far is None or far.addr is None else str(far.addr), far is not None,
                applying)


def _shown(s: Seen, tab: str) -> tuple[screens.Parts, str]:
    """Экран и команды под ним."""
    slot, net, addr = int(s.slot.id), s.nets[0] if s.nets else "", s.addr or ""
    if addr:
        known = words.code(addr)
    else:
        known = words.stub(words.UNKNOWN if s.linked or not s.slot.usable else terms.APPLYING if s.applying else terms.NO_LINK)
    rows = [(words.LAN, words.code(net) if net else words.stub(words.NO_NETS, words.NET_PLACEHOLDER)), (words.ADDR, known)]
    notes = [words.FIRST_ONLY] if len(s.nets) > 1 else []
    if not s.slot.usable:
        notes.append(terms.OTHER_LINE)
    steps = kb.path_of(slot, terms.name(slot, str(s.slot.name)))
    recipe = (words.openwrt if tab == keys.OW else words.mikrotik)(net or words.NET_PLACEHOLDER, addr or words.PLACEHOLDER)
    return (words.page(steps, rows, notes, keys.tabs(slot, tab, addr)), common.under()), recipe


def _wanted(val: str) -> tuple[str, str | None]:
    """Вкладка и адрес из кнопки; адрес не по форме — как не названный: спросим шлюз."""
    tab, _, addr = val.partition(keys.CARRIED)
    try:
        carried: str | None = str(ipaddress.IPv4Address(addr)) if addr else None
    except ValueError:
        carried = None
    return (tab if tab in dict(keys.TABS) else keys.MT), carried


async def _below(cb: CallbackQuery, db: Db, recipe: str) -> None:
    bot, place, _ = show.origin(cb)
    await show.below(bot, db, place, (recipe, None))


async def issue(cb: CallbackQuery, db: Db, data: Mapping[str, Any], slot: int, *, toast: str = "", alert: bool = False,
                state: FSMContext | None = None) -> None:
    """Исход включения VPN за шлюзом: экран на месте нажатого с исходом (`outcome.done_here`), команды MikroTik — под
    ним. Экран не собрался — исход скажет главная, команд нет."""
    try:
        parts, recipe = _shown(await _seen(data["link"], slot, None), keys.MT)
    except RemoteError:
        parts, recipe = None, ""

    async def ready() -> screens.Parts | None:
        return parts
    await outcome.done_here(cb, db, ready, data, toast=toast, alert=alert, trace=toast, state=state)
    if parts is not None:
        await _below(cb, db, recipe)


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot = callback_data.slot
    tab, addr = _wanted(callback_data.val)
    try:
        parts, recipe = _shown(await _seen(link, slot, addr), tab)
    except RemoteError as e:
        await common.lost(cb, db, e, state, dict(data, link=link))
        return
    await state.clear()
    await show.edit_nav(cb, db, *parts)
    await _below(cb, db, recipe)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.gateways.router")
    router.callback_query(GwSlotCB.filter(F.action == kb.ROUTER))(on_open)
    return router


__all__ = ["issue", "make_router"]
