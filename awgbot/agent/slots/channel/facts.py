"""facts.py — канал слота чтением (`model.Channel`): без запросов к шлюзу, только то, что уже лежит у сервера.

«На связи» — сессия открыта И рукопожатие линка свежее (`FRESH_S`): прикладного опроса в канале нет намеренно, и
полуоткрытая сессия (у шлюза выдернули питание) перестаёт врать не позже, чем протухнет рукопожатие. Свежесть не
узнать (`peers.show` отказал) — `link_fresh = None`, «на связи» — по сессии. Открытая сессия — живая по реестру И
записанная в снимке базы: «на связи» всегда с моментом открытия (`since`). Выпуск шлюза — приветствие открытой
сессии, без неё — последний снимок; прочие факты шлюза — из последнего снимка; «нет данных» — `None`, а не «нет».
Бот шлюза (он у шлюза есть всегда): кто бот — адаптер снимка; снимок назвал адаптеры без бота (бот не работает) —
не назван; снимка с адаптерами ещё не было — что назвал мессенджер при вводе токена (только тогда читается секрет
токена); связь бота с мессенджером — слово адаптера снимка (адаптера или слова нет — «не узнать»); уведомления,
ждущие на шлюзе (`attn`), — пока своего канала у шлюза нет. Расхождение часов — `ts`
снимка по часам шлюза против момента приёма по часам сервера (доставка внутри линка — доли секунды); меньше двух
минут — не показывается.
"""
from __future__ import annotations

import ipaddress
import logging
from datetime import datetime
from typing import Final

from awgbot.agent.slots import _bare
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.channel import record
from awgbot.agent.slots.channel.session import Sess
from awgbot.agent.slots.model import Bot, BotIdent, Channel, SlotId
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan.snapshot import Heard, Snapshot
from awgbot.common.version import numbers
from awgbot.proto import release as own_release
from awgbot.proto.types import VERSION_MAX, Addr4, IfName, Moment, Seconds, Version

log = logging.getLogger("awgbot.agent.slots")

FRESH_S: Final = 180                    # с — рукопожатие линка не старше: шлюз «на связи»
SKEW_S: Final = 120                     # с — расхождение часов меньше — не показывается
ATTN_MAX: Final = 999


def handshake(ctx: Ctx, iface: str) -> tuple[bool, datetime | None]:
    """(узнали ли, момент последнего рукопожатия линка); пира нет — узнали, рукопожатия не было."""
    try:
        peers = ctx.peers.show(IfName(iface))
    except Exception:                                     # noqa: BLE001 — не узнать ≠ нет
        return False, None
    moments = [ctx.clock.parse(p.handshake) for p in peers if p.handshake]
    return True, (max(moments) if moments else None)


class Shakes:
    """Рукопожатия линков одного такта: каждый линк читается у службы хоста не больше раза за такт, сколько бы шагов
    такта о нём ни спросили."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._got: dict[str, tuple[bool, datetime | None]] = {}

    def of(self, iface: str) -> tuple[bool, datetime | None]:
        got = self._got.get(iface)
        if got is None:
            got = self._got[iface] = handshake(self._ctx, iface)
        return got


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


def _skew(ctx: Ctx, slot: int) -> Seconds | None:
    ts, at = ctx.store.state.text("gwlink_snap_ts", slot), ctx.store.state.text("gwlink_snap_at", slot)
    if not ts or not at:
        return None
    try:
        got = abs(int(ctx.clock.parse(ts).timestamp() - ctx.clock.parse(at).timestamp()))
    except ValueError:
        return None
    return Seconds(got) if got >= SKEW_S else None


def _bot(ctx: Ctx, slot: int) -> Bot | None:
    try:
        return ctx.parts.bot.bot(SlotId(slot))
    except Exception as e:                                # noqa: BLE001 — бот не узнать: «нет данных»
        if ctx.live.tell_once(f"{slot}:channel_bot:{e}"):
            log.warning("slots: бот шлюза слота %s не прочитан: %s", slot, e)
        return None


def _srv_ep(ctx: Ctx, slot: int) -> Addr4 | None:
    try:
        return ctx.parts.gw.srv_ep(SlotId(slot))
    except Exception as e:                                # noqa: BLE001 — подстановку не узнать: нет её
        if ctx.live.tell_once(f"{slot}:channel_srv_ep:{e}"):
            log.warning("slots: адрес сервера, доказанный шлюзом слота %s, не прочитан: %s", slot, e)
        return None


def heard(snap: Snapshot | None) -> Heard | None:
    """Связь бота шлюза с мессенджером по снимку: адаптер бота и его слово; нет адаптера или слова — не узнать."""
    tg = next((a for a in (snap.adapters if snap is not None else None) or () if a.p == ident.PROVIDER), None)
    return tg.heard if tg is not None else None


def bots(ctx: Ctx, slot: int, snap: Snapshot | None) -> BotIdent | None:
    """Кто бот шлюза: адаптер снимка; снимок назвал адаптеры без бота (бот не работает) — не назван; снимка с
    адаптерами ещё не было — по токену."""
    adapters = snap.adapters if snap is not None else None
    tg = next((a for a in adapters or () if a.p == ident.PROVIDER), None)
    if tg is not None:
        return BotIdent(provider=tg.p, handle=tg.handle[:32], name=tg.name[:64])
    if adapters is not None:
        return None                         # бот не работает: секрет на каждом чтении канала не читаем
    # снимка с адаптерами ещё не было — кто бот, по токену: только здесь нужен файл секретов
    bot = _bot(ctx, slot)
    return bot.identity if bot is not None else None


def channel(ctx: Ctx, sess: Sess | None, row: SlotRow) -> Channel:
    """Канал слота `row`; `sess` — живая сессия слота, прочитанная реестром до снимка базы, в котором идёт чтение."""
    slot = row.id
    known, hs = handshake(ctx, row.link_if)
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
    bot = bots(ctx, slot, snap)
    attn = snap.attn if snap is not None and snap.attn else None
    since = rec.get("since") if rec is not None else None
    return Channel(
        slot=SlotId(slot), online=sess is not None and fresh is not False, link_fresh=fresh,
        since=Moment(since) if isinstance(since, str) and since else None, seen_at=seen,
        ever=bool(seen or snap is not None), has_snap=snap is not None,
        snapshot_at=_moment(ctx.store.state.text("gwlink_snap_at", slot)), version=Version(version[:VERSION_MAX]),
        awg_generation=snap.awg_generation if snap is not None else None, outdated=outdated, other=other,
        clock_skew=_skew(ctx, slot), egress_ok=snap.egress_ok if snap is not None else None,
        lan_addr=_addr(snap.lan_addr if snap is not None else None), bot=bot,
        attn=min(int(attn), ATTN_MAX) if attn else None, srv_ep=_srv_ep(ctx, slot),
        fault=record.fault_of(ctx, slot), bot_heard=heard(snap))


__all__ = ["ATTN_MAX", "FRESH_S", "SKEW_S", "Shakes", "age", "bots", "channel", "handshake", "heard"]
