"""drift.py — «🛰 Расхождения конфигурации» шлюза: что на шлюзе иначе, чем выдал сервер, — на момент показа, а не
уведомления. Вход — ссылка `list-drift-N` уведомления о расхождении (её «и ещё N» и «весь список») и дверь `drift`.

Всё знает сервер: расхождение он считает по последнему снимку шлюза, шлюзу вызовов нет. Шлюз не на связи — сказано, что
сравнение по его данным на момент снимка; снимка не было — сравнивать не с чем, и это не «актуальна». Устройства
администратора — именами, какие сервер знает, страницами; их адреса одной настройкой обвязки — только когда группами
сказать нечего (адреса те же, порядок другой). Что шлюз не применил — с причиной его отказа: уведомление с нею уже могло
уйти из чата. Шлюз сняли — список шлюзов (нажатие) или главная (ссылка).
"""
from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT, Cfg, Channel, Drift, DriftItem
from awgbot.bot import errors, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import drift as kb
from awgbot.bot.keyboards.gateways import terms as gw
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.gateway.why import cfg_why
from awgbot.render.gateways import drift as words
from awgbot.render.gateways import terms

ADMIN_IPS: Final = "admin_ips"
GROUPS: Final = tuple(words.GROUPS)         # порядок групп устройств администратора


def _entries(items: Sequence[DriftItem]) -> list[DriftItem]:
    """Строки страниц по порядку: настройки обвязки, затем устройства администратора группами."""
    admins = [i for i in items if i.kind in GROUPS]
    env = [i for i in items if i.kind == "env" and (i.key != ADMIN_IPS or not admins)]
    return [*env, *sorted(admins, key=lambda i: GROUPS.index(i.kind))]


def _blocks(chunk: Sequence[DriftItem], entries: Sequence[DriftItem]) -> list[str]:
    blocks = [words.settings([words.env(str(i.key), str(i.mine), str(i.theirs)) for i in chunk if i.kind == "env"])]
    for kind in GROUPS:
        rows = [(str(i.mine if kind == "admin_missing" else i.theirs), str(i.name)) for i in chunk if i.kind == kind]
        if rows:
            blocks.append(words.group(kind, rows, sum(1 for i in entries if i.kind == kind)))
    return blocks


def _head(usable: bool, ch: Channel, clock: Clock) -> list[str]:
    stale = not ch.online and ch.has_snap and ch.snapshot_at is not None
    return words.head(usable, clock.tg_dt(ch.snapshot_at) if stale and ch.snapshot_at is not None else "")


def _why(cfg: Cfg | RemoteError) -> dict[str, str]:
    """Раздел документа → почему шлюз его не применил; документа не узнать — пусто: расхождения видны и без причин."""
    if isinstance(cfg, RemoteError):
        errors.note(cfg, errors.kind_of(cfg))
        return {}
    return {str(f.section): cfg_why(str(f.why.code), str(f.why.key), int(f.why.n)) for f in cfg.failed}


async def parts(link: Link, clock: Clock, slot: int, place: Place | None) -> screens.Parts:
    """(текст, панель); слота нет — отказ «слота нет» наружу."""
    slots = link.of(slots_api.Api, "slots")
    got, cfg = await asyncio.gather(
        link.batch(slots.get.call(slot), slots.drift.call(slot), slots.channel.call(slot)),
        reads.tried(slots.cfg(slot), limit=common.SLOW_READ))
    s, drift, ch = reads.batch_ok(got, NO_SLOT)
    why = _why(cfg)
    steps = gw.path_of(slot, terms.name(slot, str(s.name)))
    d: Drift = drift
    broken = [str(i.kind) for i in d.items if i.kind in words.BROKEN]
    entries = _entries(d.items)
    head = _head(bool(s.usable), ch, clock)
    refused = words.refused(why, broken)
    if not entries and not broken and not refused:
        return words.page(steps, [*head, words.clean(bool(ch.has_snap))], "", at=(0, 1)), common.under()
    chunk, cur, total = paging.cut(entries, paging.page_of(place, kb.SCREEN, slot))
    n = len(entries) + len(broken)
    blocks = [*head, words.count(n) if n else "", *_blocks(chunk, entries), words.broken(broken, why), refused,
              words.cut(bool(d.cut))]
    return words.page(steps, blocks, kb.turns(slot, cur, total), at=(cur, total)), common.under()


async def _screen(ref: int, *, link: Link, clock: Clock, place: Place | None = None, **_: Any) -> screens.Parts | None:
    """Вид `gw_drift`: шлюза нет (сняли, чужой номер ссылки) — экрана нет."""
    try:
        return await parts(link, clock, ref, place)
    except RemoteError as e:
        if common.gone(e):
            return None
        raise


screens.register(gw.DRIFT_KIND, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    """Дверь и листание: экран на месте нажатого."""
    place, slot = show.origin(cb)[1], callback_data.slot
    await common.opened(cb, db, state, dict(data, link=link, clock=clock), lambda: parts(link, clock, slot, place))


def make_router() -> Router:
    router = Router(name="admin.gateways.drift")
    router.callback_query(GwSlotCB.filter(F.action == gw.DRIFT))(on_open)
    return router


__all__ = ["make_router", "parts"]
