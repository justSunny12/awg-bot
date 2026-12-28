"""facts.py — канал слота чтением (`model.Channel`): без запросов к шлюзу, только то, что уже лежит у сервера.

«На связи» — сессия открыта И рукопожатие линка свежее (`FRESH_S`): прикладного опроса в канале нет намеренно, и
полуоткрытая сессия (у шлюза выдернули питание) перестаёт врать не позже, чем протухнет рукопожатие. Свежесть не
узнать (`peers.show` отказал) — `link_fresh = None`, «на связи» — по сессии. Открытая сессия — живая по реестру И
записанная в снимке базы: «на связи» всегда с моментом открытия (`since`). Выпуск шлюза — приветствие открытой
сессии, без неё — последний снимок; прочие факты шлюза — из последнего снимка; «нет данных» — `None`, а не «нет».
Расхождение часов — `ts`
снимка по часам шлюза против момента приёма по часам сервера (доставка внутри линка — доли секунды); меньше двух
минут — не показывается.
"""
from __future__ import annotations

import ipaddress
import logging
from datetime import datetime
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _bare
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.channel import record
from awgbot.agent.slots.channel.session import Sess
from awgbot.agent.slots.model import Channel, SlotId
from awgbot.agent.slots.store import SlotRow
from awgbot.common.version import numbers
from awgbot.proto.errors import ApiError
from awgbot.proto import release as own_release
from awgbot.proto.types import VERSION_MAX, Addr4, IfName, Moment, Version

log = logging.getLogger("awgbot.agent.slots")

FRESH_S: Final = 180                    # с — рукопожатие линка не старше: шлюз «на связи»
SKEW_S: Final = 120                     # с — расхождение часов меньше — не показывается


def _no_iface(e: Exception) -> bool:
    """Отказ `peers.show` — «интерфейса в ядре нет»: служба хоста говорит это только кодом `failed` (договор
    `iface.show`; так же судит `peers/alive.py`); у отказа модуля — вложенной формой `unavailable{via: core, code}`.
    Прочие отказы ничего об интерфейсе не говорят."""
    if isinstance(e, HostRefused):
        return e.refusal.code == "failed"
    return isinstance(e, ApiError) and e.name == "unavailable" and e.data.get("via") == "core" \
        and e.data.get("code") == "failed"


def _read(ctx: Ctx, iface: str) -> tuple[bool, datetime | None, bool]:
    """(узнали ли, момент последнего рукопожатия, интерфейса нет); пира нет — узнали, рукопожатия не было."""
    try:
        peers = ctx.peers.show(IfName(iface))
    except Exception as e:                                # noqa: BLE001 — не узнать ≠ нет
        return False, None, _no_iface(e)
    moments = [ctx.clock.parse(p.handshake) for p in peers if p.handshake]
    return True, (max(moments) if moments else None), False


class Shakes:
    """Рукопожатия линков одного такта: каждый линк читается у службы хоста не больше раза за такт, сколько бы шагов
    такта о нём ни спросили.

    `of` — (узнали ли, момент рукопожатия): отказ чтения любого вида — «не узнать» (сессии и карточка не судят по
    разовому сбою `awg show`). `absent` — отказ был «интерфейса в ядре нет»: его берёт только суждение о молчании,
    где отсчёт порога сглаживает разовый сбой."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._got: dict[str, tuple[bool, datetime | None, bool]] = {}

    def _get(self, iface: str) -> tuple[bool, datetime | None, bool]:
        got = self._got.get(iface)
        if got is None:
            got = self._got[iface] = _read(self._ctx, iface)
        return got

    def of(self, iface: str) -> tuple[bool, datetime | None]:
        known, at, _ = self._get(iface)
        return known, at

    def absent(self, iface: str) -> bool:
        return self._get(iface)[2]


def age(ctx: Ctx, at: datetime | None) -> float | None:
    return None if at is None else (ctx.clock.now() - at).total_seconds()


def _moment(text: str | None) -> Moment | None:
    return Moment(text) if text else None


def _addr(text: str | None) -> Addr4 | None:
    if not text:
        return None
    try:
        return Addr4(str(ipaddress.IPv4Address(text)))
    except ValueError:
        return None


def _skew(ctx: Ctx, slot: int) -> int | None:
    """Часы шлюза минус часы сервера, с: `ts` снимка против момента приёма; меньше `SKEW_S` — `None`."""
    ts, at = ctx.store.state.text("gwlink_snap_ts", slot), ctx.store.state.text("gwlink_snap_at", slot)
    if not ts or not at:
        return None
    try:
        got = int(ctx.clock.parse(ts).timestamp() - ctx.clock.parse(at).timestamp())
    except ValueError:
        return None
    return got if abs(got) >= SKEW_S else None


def _srv_ep(ctx: Ctx, slot: int) -> Addr4 | None:
    try:
        return ctx.parts.gw.srv_ep(SlotId(slot))
    except Exception as e:                                # noqa: BLE001 — подстановку не узнать: нет её
        if ctx.live.tell_once(f"{slot}:channel_srv_ep:{e}"):
            log.warning("slots: адрес сервера, доказанный шлюзом слота %s, не прочитан: %s", slot, e)
        return None


def channel(ctx: Ctx, sess: Sess | None, row: SlotRow) -> Channel:
    """Канал слота `row`; `sess` — живая сессия слота, прочитанная реестром до снимка базы, в котором идёт чтение."""
    slot = row.id
    known, hs, _ = _read(ctx, row.link_if)
    hs_age = age(ctx, hs)
    fresh = (hs_age is not None and hs_age <= FRESH_S) if known else None
    rec = record.session(ctx, slot) if sess is not None else None
    if rec is None:
        # записи в снимке нет — сессия закрылась, пока читали: её нет и для «на связи», и для выпуска
        sess = None
    snap = ctx.store.state.snap(slot)
    seen = record.seen_at(ctx, slot)
    # Снимок закрытие сессии не снимает, а новый приходит уже после приветствия: версия снимка первой назвала бы
    # выпуск прежней сессии вернувшемуся шлюзу, сменившему выпуск.
    version = (sess.agent if sess is not None and sess.agent else "") or \
        (snap.agent_version if snap is not None and snap.agent_version else "")
    other = _bare.other(ctx, slot)
    outdated = bool(other is None and numbers(version) and numbers(version) < numbers(own_release.VERSION))
    since = rec.get("since") if rec is not None else None
    return Channel(
        slot=SlotId(slot), online=sess is not None and fresh is not False, link_fresh=fresh,
        since=Moment(since) if isinstance(since, str) and since else None, seen_at=seen,
        ever=bool(seen or snap is not None), has_snap=snap is not None,
        snapshot_at=_moment(ctx.store.state.text("gwlink_snap_at", slot)), version=Version(version[:VERSION_MAX]),
        awg_generation=snap.awg_generation if snap is not None else None, outdated=outdated, other=other,
        clock_skew=_skew(ctx, slot), egress_ok=snap.egress_ok if snap is not None else None,
        lan_addr=_addr(snap.lan_addr if snap is not None else None), srv_ep=_srv_ep(ctx, slot),
        fault=record.fault_of(ctx, slot))


__all__ = ["FRESH_S", "SKEW_S", "Shakes", "age", "channel"]
