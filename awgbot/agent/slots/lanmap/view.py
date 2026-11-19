"""view.py — чтения локальных сетей: сети слота, пространство, связь подсетей.

Связь подсетей — часть VPN-транзита: слоты с транзитом связаны всегда, подсети соседа — его префикс в туннеле
(в конфиге линка), а показывают соседа его адресами в туннеле. Почему связи нет (`Peers.off`), по порядку:
адреса в туннеле выключены целиком (`off`), шлюз слота на другой линии выпусков (`line`), у слота выключен
VPN-транзит (`transit`), слотов с транзитом меньше двух (`few`).

Резолвер шлюза с VPN-транзитом — свой резолвер пользователей сервера (первый адрес DNS конфигов), если он частный
и поставлен; не поставлен — своего нет, шлюз возьмёт запасной через аплинк. «Поставлен ли» не узнать — адрес
остаётся: молчание службы хоста не меняет шлюзу резолвер.
"""
from __future__ import annotations

import ipaddress
import logging
from dataclasses import replace

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.lanmap import space as sp
from awgbot.agent.slots.lanmap.world import World, peer_prefixes, row, split, twins
from awgbot.agent.slots.model import Delivery, Lan, Peer, PeerNets, PeerNetsSeen, Peers, SlotId, Space, Twin
from awgbot.agent.slots.store import SlotRow
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Moment, Net4, SysText

log = logging.getLogger("awgbot.agent.slots")


def pairs(w: World, r: SlotRow) -> list[Twin]:
    return [Twin(real=Net4(str(a)), twin=Net4(str(t))) for a, t in twins(w, r)]


def space_of(ctx: Ctx, w: World, r: SlotRow) -> Space:
    """Адреса в туннеле глазами слота. У подсети вне таблицы шире /16 или внутри пространства, накрывающей префикс
    соседа, — `blocks_link`: на шлюзе она пересеклась бы с его AllowedIPs, и конфиг линка не соберётся, пока её не
    сменят."""
    if w.problem is not None:
        return Space(problem=w.problem, table_error="", issues=[])
    issues = split(r, w.space)[1]
    peers = peer_prefixes(w, r)
    out = []
    for it in issues:
        blocks = it.kind in ("reserved", "wide") and any(sp.net_of(it.net).overlaps(p) for p in peers)
        out.append(replace(it, blocks_link=True) if blocks else it)
    error: SysText = ctx.store.state.text("lanmap_error") or ""
    return Space(problem=None, table_error=error, issues=out)


def resolver_of(ctx: Ctx) -> Addr4 | None:
    try:
        users = ctx.resolver.users()
    except (ApiError, HostRefused) as e:
        log.warning("slots: резолвер пользователей не прочитан: %s", e)
        return None
    try:
        dns1 = ipaddress.IPv4Address(str(users.dns1))
    except ValueError:
        return None
    if users.installed is False or not any(dns1 in p for p in sp.PRIVATE):
        return None
    return Addr4(str(dns1))


def _lists(ctx: Ctx, slot: int) -> Delivery:
    """Ответ шлюза на последнюю доставку фидов (запись `gwlink_lists_N` части доставок: `ok`, `at`); записи нет —
    не было. Причину отказа и «ушла, ответа нет» знает часть доставок — здесь их нет."""
    rec = ctx.store.state.obj("gwlink_lists", slot)
    if not rec:
        return Delivery(state="none", why=None, at=None)
    at = rec.get("at")
    return Delivery(state="ok" if rec.get("ok") is True else "failed", why=None,
                    at=Moment(at) if isinstance(at, str) and at else None)


def lan(ctx: Ctx, w: World, slot: int) -> Lan:
    r = row(w, slot)
    snap = ctx.store.state.snap(r.id)
    addr = None
    if snap is not None and snap.lan_addr:
        try:
            addr = Addr4(str(ipaddress.IPv4Address(snap.lan_addr)))
        except ValueError:
            addr = None
    peer_ack = None
    if snap is not None and snap.peer_nets is not None:
        peer_ack = PeerNetsSeen(ok=snap.peer_nets.ok, missing=[m[:64] for m in snap.peer_nets.missing])
    peer_nets = [Net4(str(p)) for p in peer_prefixes(w, r)]
    links = [SlotId(n) for n in w.transit if n != r.id] if peer_nets else []
    return Lan(slot=SlotId(r.id), nets=[Net4(n) for n in r.lan_subnets], twins=pairs(w, r), addr=addr,
               space=space_of(ctx, w, r), resolver=resolver_of(ctx), peer_nets=peer_nets, peer_links=links,
               lists=_lists(ctx, r.id), peer_ack=peer_ack)


def peers(w: World, slot: int) -> Peers:
    r = row(w, slot)
    if w.problem is not None:
        return Peers(off="off", peers=[])
    if r.id in w.bare:
        return Peers(off="line", peers=[])
    if not r.lan_mode:
        return Peers(off="transit", peers=[])
    if len(w.transit) < 2:
        return Peers(off="few", peers=[])
    return Peers(off="", peers=[_peer(w, n) for n in w.transit if n != r.id])


def _peer(w: World, n: int) -> Peer:
    return Peer(slot=SlotId(n), twins=[t.twin for t in pairs(w, row(w, n))])


def peer_nets(w: World) -> PeerNets:
    if w.problem is not None:
        return PeerNets(state="off", slots=[])
    if len(w.transit) < 2:
        return PeerNets(state="few", slots=[])
    return PeerNets(state="ok", slots=[_peer(w, n) for n in w.transit])


def lan_space(w: World) -> Net4 | None:
    return None if w.problem is not None else Net4(str(w.space))


__all__ = ["lan", "lan_space", "pairs", "peer_nets", "peers", "resolver_of", "space_of"]
