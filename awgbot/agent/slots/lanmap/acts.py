"""acts.py — действия локальных сетей слота: подсети (`lan_nets`), их проверка без записи (`lan_check`) и VPN-транзит
(`lan_mode`; первую подсеть пишет и убирает вместе с собой).

Правки пишут строку слота одной транзакцией («прочитал — решил — записал»), затем — сейчас, отказом не возвращая
записанного: таблица адресов в туннеле и таблицы слотов (`ensure`; не встала — подсети записаны,
`Space.table_error` назовёт отказ), пересчёт и доставка документов всех слотов (подсети соседей и транзит меняют
документы других слотов), слово `role` (адреса в туннеле — его часть). Транзит меняет и форвардинг линк ↔ линк:
его ставит такт файервола по коммиту записи.
"""
from __future__ import annotations

import logging

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.lanmap import nets
from awgbot.agent.slots.lanmap import space as sp
from awgbot.agent.slots.lanmap.table import Table
from awgbot.agent.slots.lanmap.view import pairs
from awgbot.agent.slots.lanmap.world import users_nets, world
from awgbot.agent.slots.model import LAN_NEEDED, LAN_REFUSED, LAN_SPACE, LanPut, LanRefused, LanSorted, LanText
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Net4

log = logging.getLogger("awgbot.agent.slots")


def _after(ctx: Ctx, table: Table) -> None:
    try:
        table.ensure()
    except (HostRefused, ApiError) as e:
        log.warning("slots: адреса в туннеле после правки не доведены: %s", e)
    p = ctx.parts
    _slot.later("документы слотов", lambda: _documents(ctx))
    _slot.later("слово role", lambda: p.channel.role(None))


def _documents(ctx: Ctx) -> None:
    ctx.parts.cfg.settle_deliver(None)


def _sorted(ctx: Ctx, slot: int, raw: str, users: list[str]) -> tuple[list[sp.Net], list[LanRefused]]:
    """Разбор присланного по нынешним пространству, подсетям пользователей и линкам."""
    space, _fine = sp.parse_space(ctx.conf.get(LAN_SPACE))
    return nets.sort_out(slot, raw, space, users, [r.link_cidr for r in ctx.store.rows.all()])


def _taken(ctx: Ctx, slot: int, raw: str, users: list[str]) -> tuple[list[sp.Net], list[LanRefused]]:
    """`_sorted`, а ни одной годной — отказ `lan_refused`."""
    kept, refused = _sorted(ctx, slot, raw, users)
    if not kept:
        raise ApiError("failed", {"why": LAN_REFUSED, "refused": nets.refused_data(refused)})
    return kept, refused


def lan_check(ctx: Ctx, slot: int, text: LanText) -> LanSorted:
    row = _slot.row_of(ctx, slot)
    kept, refused = _sorted(ctx, row.id, str(text or ""), users_nets(ctx))
    return LanSorted(kept=[Net4(str(n)) for n in kept], refused=refused)


def lan_nets(ctx: Ctx, table: Table, slot: int, text: LanText) -> LanPut:
    raw = str(text or "").strip()
    users = users_nets(ctx)
    kept: list[sp.Net] = []
    refused: list[LanRefused] = []
    with ctx.live.lock, ctx.store.tx(immediate=True):
        row = _slot.row_of(ctx, slot)
        if row.lan_mode and nets.blank(raw):
            # без подсети обвязка шлюза не найдёт свой интерфейс локальной сети — документ ушёл бы в отказ
            raise ApiError("failed", {"why": LAN_NEEDED})
        if not nets.blank(raw):
            # ни одной годной — прежние не трогаются: иначе опечатка стирала бы список и обходила запрет при
            # VPN-транзите
            kept, refused = _taken(ctx, row.id, raw, users)
        ctx.store.rows.lan_put(row.id, [str(n) for n in kept])
    _after(ctx, table)
    w = world(ctx)
    now = next((r for r in w.rows if r.id == int(slot)), None)    # слот могли снять между записью и чтением
    return LanPut(kept=[Net4(str(n)) for n in kept], refused=refused, twins=[] if now is None else pairs(w, now))


def lan_mode(ctx: Ctx, table: Table, slot: int, on: bool, net: Net4 | None = None) -> None:
    users = users_nets(ctx) if on and net is not None else []
    with ctx.live.lock, ctx.store.tx(immediate=True):
        row = _slot.row_of(ctx, slot)
        if net is not None and len(row.lan_subnets) < 2:
            # отказ ниже откатывает и подсеть: транзакция одна
            if on and row.lan_subnets != (str(net),):
                kept, _ = _taken(ctx, row.id, str(net), users)
                ctx.store.rows.lan_put(row.id, [str(n) for n in kept])
            elif not on and row.lan_subnets == (str(net),):
                ctx.store.rows.lan_put(row.id, [])
            row = _slot.row_of(ctx, slot)
        why = nets.mode_refused(ctx, row, on)
        if why:
            raise ApiError("failed", {"why": why})
        ctx.store.rows.mode_put(row.id, on)
    _after(ctx, table)


__all__ = ["lan_check", "lan_mode", "lan_nets"]
