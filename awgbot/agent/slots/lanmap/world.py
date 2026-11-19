"""world.py — что части локальных сетей знают за одно чтение: строки слотов, пространство и его проблема,
слоты с VPN-транзитом, подсети слота в туннеле.

Адреса в туннеле — доступ устройств администратора и соседних сетей к локальным сетям шлюзов, а не РФ-доступ:
выключатель РФ-доступа их не выключает — они действуют, пока у слотов есть подсети.

VPN-транзит слота считается, когда он включён и подсети заданы (без них адресов в туннеле нет, а включение
транзита их и так требует); слот в замене устройства и слот чужой линии в транзит не входят: шлюз чужой линии
соседом не бывает. Одно правило на связь подсетей, конфиг линка и форвардинг линк ↔ линк в файерволе — иначе
они разошлись бы.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.resolver.model import INTERCEPT_ADDR
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.lanmap import space as sp
from awgbot.agent.slots.model import LAN_SPACE, LINK_CIDRS, LanIssue
from awgbot.agent.slots.store import SlotRow
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Net4

log = logging.getLogger("awgbot.agent.slots")


@dataclass(frozen=True)
class World:
    rows: tuple[SlotRow, ...]
    space: sp.Net                       # действующее пространство (настройка не годится — умолчание)
    problem: sp.Problem | None          # почему адреса в туннеле выключены целиком
    transit: tuple[int, ...]            # слоты с VPN-транзитом по порядку строк
    bare: frozenset[int]                # слоты чужой линии


def users_nets(ctx: Ctx) -> list[str]:
    """Подсети пользователей (основной интерфейс и окно переезда); не узнать — пусто (проверка мимо)."""
    try:
        return [str(i.subnet) for i in ctx.peers.ifaces()]
    except (ApiError, HostRefused) as e:
        log.warning("slots: подсети пользователей не прочитаны: %s", e)
        return []


def _service_addrs(ctx: Ctx) -> list[str]:
    out = [INTERCEPT_ADDR]
    try:
        out.insert(0, str(ctx.resolver.admin_addr()))    # только адрес: без службы хоста и пробы резолвера
    except (ApiError, HostRefused) as e:
        log.warning("slots: адрес резолвера администратора не прочитан: %s", e)
    return out


def _mark_clash(ctx: Ctx, slots: list[int]) -> bool:
    """Метка условной маршрутизации задевает биты меток слотов; метку не узнать — проверка мимо."""
    try:
        return sp.mark_clash(ctx.traffic.get().mark(), slots)
    except (ApiError, HostRefused) as e:
        log.warning("slots: метка маршрутизации не прочитана: %s", e)
        return False


def world(ctx: Ctx) -> World:
    with ctx.store.snapshot():
        rows = tuple(ctx.store.rows.all())
        bare = frozenset(r.id for r in rows if not _slot.usable(ctx, r.id))
        replacing = frozenset(r.id for r in rows if _slot.replacing(ctx, r.id))
    transit = tuple(r.id for r in rows if r.lan_mode and r.lan_subnets and r.id <= sp.MAX_SLOTS
                    and r.id not in bare and r.id not in replacing)
    space, fine = sp.parse_space(ctx.conf.get(LAN_SPACE))
    links = [str(c) for c in ctx.conf.get(LINK_CIDRS)] + [r.link_cidr for r in rows]
    problem = sp.problem(space, fine, users_nets(ctx), links, _service_addrs(ctx))
    if problem is None and _mark_clash(ctx, [r.id for r in rows]):
        problem = "mark"
    return World(rows=rows, space=space, problem=problem, transit=transit, bare=bare)


def row(w: World, slot: int) -> SlotRow:
    got = next((r for r in w.rows if r.id == int(slot)), None)
    if got is None:
        raise _slot.no_slot()
    return got


def split(row: SlotRow, space: sp.Net) -> tuple[list[tuple[sp.Net, sp.Net]], list[LanIssue]]:
    """(пары «настоящая, в туннеле», подсети вне таблицы) по порядку списка слота. Вне таблицы — данные, которые
    ввод теперь не примет: шире /16, внутри пространства, адрес в туннеле пересекается с адресом прежней подсети
    слота (видна только первая)."""
    kept: list[tuple[sp.Net, sp.Net]] = []
    issues: list[LanIssue] = []
    if row.id > sp.MAX_SLOTS:
        return kept, issues
    for raw in row.lan_subnets:
        try:
            net = sp.net_of(raw)
        except ValueError:
            continue
        if sp.too_wide(net):
            issues.append(LanIssue(kind="wide", net=Net4(str(net)), twin=None, other=None, other_twin=None,
                                   blocks_link=False))
            continue
        if sp.in_space(net, space):
            issues.append(LanIssue(kind="reserved", net=Net4(str(net)), twin=None, other=Net4(str(space)),
                                   other_twin=None, blocks_link=False))
            continue
        other = sp.twin_clash(row.id, net, [r for r, _t in kept], space)
        if other is not None:
            issues.append(LanIssue(kind="overlap", net=Net4(str(net)),
                                   twin=Net4(str(sp.twin_net(row.id, net, space))), other=Net4(str(other)),
                                   other_twin=Net4(str(sp.twin_net(row.id, other, space))), blocks_link=False))
            continue
        kept.append((net, sp.twin_net(row.id, net, space)))
    return kept, issues


def twins(w: World, row: SlotRow) -> list[tuple[sp.Net, sp.Net]]:
    """Подсети слота, которые стоят в таблице; пространство выключено — пусто."""
    return [] if w.problem is not None else split(row, w.space)[0]


def peer_prefixes(w: World, row: SlotRow) -> list[sp.Net]:
    """Подсети соседей в туннеле для слота (они же — в AllowedIPs шлюзовой стороны линка): у слота VPN-транзит —
    префиксы (/16) других слотов с транзитом; иначе пусто. От подсетей соседей не зависят: правка подсетей слота
    конфиги других линков не меняет, меняет только включение и выключение транзита. Пространство выключено или
    слот чужой линии — пусто."""
    if w.problem is not None or not row.lan_mode or row.id in w.bare:
        return []
    return [sp.slot_prefix(n, w.space) for n in w.transit if n != row.id]


__all__ = ["World", "peer_prefixes", "row", "split", "twins", "users_nets", "world"]
