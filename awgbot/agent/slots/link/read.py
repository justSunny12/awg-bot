"""read.py — чтения линка: согласованное и живое (`links`, `link`), счётчики для улик (`link_state`), факты
файерволу (`fw_links`).

Согласованное — из строки слота. Живое — со слов ядра (`peers.show`, `peers.heads`): не узнать — поле `None`, а не
«лежит»; один неотвеченный линк перечень не роняет. `ok` — у линка есть пир со свежим рукопожатием (не старше трёх
минут: ключи пира обновляются каждые две, живой линк рукопожатие не пропускает); `ext_ip` — внешний адрес шлюза,
как его видит сервер с последнего рукопожатия; `port_live` — порт живого конфига, только когда он не
согласованный (сменили руками); `keys_print` — отпечаток нынешней пары ключей (`prints.key_fp`: ключ шлюза — пир
интерфейса линка со слов ядра, ключ сервера — `PublicKey` секции `Peer` шлюзовой стороны `link.slot_side`), тот же,
что у отпечатка новой пары при смене ключей; хоть одно не прочитано — пусто.

Смена ключей и строка I1 линка — у части смены ключей (`rekey_state`, `i1`; к службе хоста они не ходят).
"""
from __future__ import annotations

import ipaddress
import logging
from typing import Final, Mapping

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers.model import Head, Live
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.link import ping as _ping
from awgbot.agent.slots.link.slotlink import sides
from awgbot.agent.slots.model import GW_INTERFACE, SLOTS_MAX, Link, LinkFact, LinkState, SlotId
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire.gwchan.prints import key_fp
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Bytes, IfName, Moment, Net4, Port

log = logging.getLogger("awgbot.agent.slots")

FRESH_S: Final = 180                    # рукопожатие не старше — линк жив


def heads(ctx: Ctx) -> dict[str, Head] | None:
    """Открытое конфигов каталога AWG по имени; не прочитано — `None`."""
    try:
        return {str(h.name): h for h in ctx.peers.heads()}
    except (ApiError, HostRefused) as e:
        log.warning("slots: конфиги линков не прочитаны: %s", e)
        return None


def show(ctx: Ctx, link_if: str) -> list[Live] | None:
    try:
        return list(ctx.peers.show(IfName(link_if)))
    except (ApiError, HostRefused) as e:
        log.info("slots: линк %s со слов ядра не прочитан: %s", link_if, e)
        return None


def _fresh(ctx: Ctx, at: Moment | None) -> bool:
    if at is None:
        return False
    try:
        return ctx.clock.now().timestamp() - ctx.clock.parse(at).timestamp() <= FRESH_S
    except ValueError:
        return False


def _latest(ctx: Ctx, moments: list[Moment]) -> Moment | None:
    best: tuple[float, Moment] | None = None
    for m in moments:
        try:
            t = ctx.clock.parse(m).timestamp()
        except ValueError:
            continue
        if best is None or t > best[0]:
            best = (t, m)
    return None if best is None else best[1]


def _ext_ip(peer: Live) -> Addr4 | None:
    host = str(peer.endpoint or "").rpartition(":")[0].strip("[]")
    try:
        return Addr4(str(ipaddress.IPv4Address(host)))
    except ValueError:
        return None


def _srv_pub(ctx: Ctx, link_if: str) -> str:
    """Ключ сервера из шлюзовой стороны линка (`PublicKey` секции `Peer`); не прочитана — пусто."""
    try:
        conf = ctx.host.slot_side(link_if, "live")
    except (ApiError, HostRefused) as e:
        log.info("slots: шлюзовая сторона линка %s не прочитана: %s", link_if, e)
        return ""
    return next((ln.value for ln in conf.lines if ln.section == "Peer" and ln.key == "PublicKey"), "")


def _keys_print(ctx: Ctx, link_if: str, peers: list[Live] | None) -> str:
    if not peers:
        return ""
    return key_fp(str(peers[0].pub), _srv_pub(ctx, link_if))


def _link(ctx: Ctx, row: SlotRow, hd: Mapping[str, Head] | None) -> Link:
    srv, gw = sides(row.link_cidr)
    peers = show(ctx, row.link_if)
    ok: bool | None = None
    hs: Moment | None = None
    ext: Addr4 | None = None
    if peers is not None:
        hs = _latest(ctx, [p.handshake for p in peers if p.handshake is not None])
        ok = _fresh(ctx, hs)
        ext = next((_ext_ip(p) for p in peers if _ext_ip(p) is not None), None)
    port_live: Port | None = None
    head = None if hd is None else hd.get(row.link_if)
    if head is not None and head.port is not None and int(head.port) != row.link_port:
        port_live = Port(int(head.port))
    return Link(slot=SlotId(row.id), iface=IfName(row.link_if), port=Port(row.link_port), cidr=Net4(row.link_cidr),
                server_addr=srv, gateway_addr=gw, ok=ok, handshake_at=hs, ext_ip=ext, port_live=port_live,
                ping=_ping.cached(ctx, row.id), ping_failed=_ping.failed_recently(ctx, row.id),
                rekey=ctx.parts.rekey.rekey_state(SlotId(row.id)), i1=ctx.parts.rekey.i1(SlotId(row.id)),
                keys_print=_keys_print(ctx, row.link_if, peers))


def links(ctx: Ctx) -> list[Link]:
    rows = ctx.store.rows.all()
    if not rows:
        return []
    hd = heads(ctx)
    return [_link(ctx, r, hd) for r in rows]


def link(ctx: Ctx, slot: int) -> Link:
    row = _slot.row_of(ctx, slot)
    return _link(ctx, row, heads(ctx))


def link_state(ctx: Ctx, slot: int) -> LinkState:
    """Сырые счётчики ядра пира линка и порознь счёт байт канала конфигурации (`Live.channel_bytes`): вычитать
    канал — делу улик, перезапуск видно только по сырым. Пира нет — счётчики `None`: следующий пир начнёт с нуля, и
    прирост от нулей сошёл бы за трафик. `peers.show` отказал (служба хоста молчит или интерфейса нет в ядре) —
    отказ как есть: «не узнать» — не нули и не «линк лежит»."""
    row = _slot.row_of(ctx, slot)
    peers = list(ctx.peers.show(IfName(row.link_if)))
    ch_rx, ch_tx = ctx.live.channel_bytes(row.id)
    if not peers:
        return LinkState(handshake=None, rx=None, tx=None, channel_rx=Bytes(ch_rx), channel_tx=Bytes(ch_tx))
    p = peers[0]
    return LinkState(handshake=p.handshake, rx=Bytes(int(p.rx)), tx=Bytes(int(p.tx)), channel_rx=Bytes(ch_rx),
                     channel_tx=Bytes(ch_tx))


def _fact(link_if: str, head: Head | None, quarantined: bool, transit: bool) -> LinkFact:
    vps4 = gw4 = None
    if head is not None and head.addrs:
        try:
            ip = ipaddress.ip_interface(str(head.addrs[0])).ip
            vps4, gw4 = Addr4(str(ip)), Addr4(str(ip + 1))
        except ValueError:
            pass
    return LinkFact(link=IfName(link_if), port=None if head is None or head.port is None else Port(int(head.port)),
                    gw4=gw4, vps4=vps4, quarantined=head.joining if head is not None else quarantined,
                    transit=transit)


def fw_links(ctx: Ctx) -> list[LinkFact]:
    """Линки слотов, заявок сопряжения без строки и линк обвязки, а также конфиги линков номеров без строки и
    заявки (их порт открыт, пока такт `slots.links` не убрал хвост). Адреса сторон — из конфига стороны сервера
    (шлюз — следующий адрес /30); карантин — по штампу сопряжения в конфиге (смена ключей после кода пишет обычный
    конфиг — карантин снят по построению), конфиг не прочитан — по открытой заявке; транзит — слот с VPN-транзитом
    (у слота чужой линии транзита нет)."""
    hd = heads(ctx)
    transit = set(int(n) for n in ctx.parts.lan.transit())
    out: list[LinkFact] = []
    seen: set[str] = set()

    def add(link_if: str, quarantined: bool, through: bool) -> None:
        if not link_if or link_if in seen:
            return
        seen.add(link_if)
        out.append(_fact(link_if, None if hd is None else hd.get(link_if), quarantined, through))

    with ctx.store.snapshot():
        rows = ctx.store.rows.all()
        joins = {n: ctx.store.state.join_head(n) for n in range(1, SLOTS_MAX + 1)}
    for r in rows:
        add(r.link_if, joins.get(r.id) is not None, r.id in transit)
    taken = {r.id for r in rows}
    for n, head in joins.items():
        if head is not None and n not in taken:
            add(head.link_if, True, False)
    base = str(ctx.conf.get(GW_INTERFACE) or "").strip()
    if base:
        add(base, False, False)
        if hd is not None:
            for n in range(2, SLOTS_MAX + 1):
                name = _slot.link_name(base, n)
                if name in hd and n not in taken:
                    add(name, False, False)
    return out


__all__ = ["FRESH_S", "fw_links", "heads", "link", "link_state", "links", "show"]
