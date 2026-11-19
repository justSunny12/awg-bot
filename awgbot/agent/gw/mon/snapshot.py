"""snapshot.py — снимок шлюза серверу (форма — `wire/gwchan/snapshot.py`), такт `gw.mon.push`.

Инвариант: снимок собирается только из того, что уже лежит локально, — ни одного сетевого вызова. Поле с походом
наружу превратило бы сборку в периодический запрос с локального адреса — ровно тот маячок, ради избавления от
которого переписывали keepalive линка и зонд живости. Поэтому выход наружу — вердикт последнего замера, а не проба.

Откуда поля: обвязка (`bundle` — строки юнита: юнит — то, с чем скрипт обвязки стартует при каждой загрузке, агент
может не помнить, как применял документ полгода назад; пометка, адрес в локальной сети при включённом VPN-транзите,
штамп контракта линка из стоящего конфига, адрес второй стороны линка при свежем рукопожатии — `srv_ep`: по нему
сервер пишет свой новый адрес в документ слота, сам он его не знает); выпуск и поколение AWG — `updates.installed()`;
адаптеры — бот, как назвал себя после `getMe` (не назвал — пусто, а не выдуманное); отпечатки документа —
`gw.cfg.prints()`; подсети соседей и выход наружу — проверки последнего замера; загрузка хоста — `health.boot()`
(сервер отличает «агент перезапустился» от «шлюз перезагрузился»); резерв и кворум — `gw.reserve.snapshot()`.

Штамп контракта линка лежит в секретном конфиге линка, а снимок будится часто (каждый коммит нижних): конфиг
перечитывается только при смене того, что меняется вместе с ним, — отпечатка раздела `link` документа и его поколения
(`gw.cfg.prints()`) и состояния обвязки (`gw.host.plumbing()`); иначе — штамп из памяти процесса.

Чтение, которому не ответила служба хоста, — поле прежнее, удачно прочитанное этим процессом (до первого удачного —
поля нет): «не узнать» не превращается на сервере в «поле исчезло». Резерв и кворум не прочитались — полей нет, как
прежде. Число ждущих событий (`attn`) — только у шлюза с ботом, чей администратор ещё не открыл диалог; отказ его
чтения не глотается: снимок без поля сервер прочёл бы как «ждущих нет» — снимок не собирается, его соберёт
следующий повод.
"""
from __future__ import annotations

import logging
from typing import Final, Hashable

from awgbot.agent.gw.host.model import Plumbing
from awgbot.agent.gw.mon import presence
from awgbot.agent.gw.mon.ctx import Ctx
from awgbot.agent.gw.mon.model import Health
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.gwchan.snapshot import ATTN_MAX, Adapter, PeerNetsSeen, QuoSnap, RsvSnap, Snapshot
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.mon")

EGRESS_KEPT_S: Final = 24 * 3600                 # вердикт выхода наружу старше — «не знаю»
MARKS: Final = ("unmarked", "confirmed", "foreign", "unconfirmed")
UNKNOWN_MARK: Final = "?"                        # пометку не узнать — прежнее слово снимка


def _bundle(ctx: Ctx) -> None:
    mem = ctx.mem
    try:
        env = ctx.near.gwhost.env()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: строки юнита для снимка не прочитаны: %s", e)
        return
    mem.bundle = {"admin_ips": " ".join(env.admin_ips), "lan_subnets": " ".join(env.lan_subnets),
                  "lan_mode": "1" if env.lan_mode else "0", "resolver": str(env.resolver or ""),
                  "peer_lan_nets": " ".join(env.peer_lan_nets)}
    mem.lan_mode = env.lan_mode


def _contract(ctx: Ctx, plumbing: Plumbing) -> None:
    mem = ctx.mem
    cfg = mem.cfg
    key: Hashable = (plumbing, None if cfg is None else (cfg.gen, cfg.prints.get("link")))
    if mem.contract is not None and mem.contract_key == key:
        return
    try:
        conf = ctx.near.gwhost.link_conf()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: конфиг линка для снимка не прочитан: %s", e)
        return
    if conf is None:
        mem.contract = ""
    else:
        try:
            mem.contract = wgconf.parse(conf.conf).stamp
        except wgconf.WgConfError:
            # конфиг старого образца или нечитаем — это тоже ответ: штампа нет
            mem.contract = ""
    mem.contract_key = key


def _cfg(ctx: Ctx) -> None:
    try:
        ctx.mem.cfg = ctx.near.cfg.prints()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: отпечатки документа для снимка не прочитаны: %s", e)


def _boot(ctx: Ctx) -> None:
    try:
        ctx.mem.boot = str(ctx.near.health.boot().id)[:64]
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: загрузка хоста для снимка не прочитана: %s", e)


def _peer_nets(h: Health | None) -> PeerNetsSeen | None:
    """Подсети других шлюзов на этом шлюзе: функции нет (проверки нет) или проверить нечем — поля нет."""
    for c in h.checks if h is not None else ():
        if c.code == "peer_nets" and c.ok is not None:
            return PeerNetsSeen(ok=c.ok, missing=tuple(c.note.names) if c.note is not None and not c.ok else ())
    return None


def _egress(ctx: Ctx, h: Health | None) -> bool | None:
    if h is None:
        return None
    try:
        age = (ctx.clock.now() - ctx.clock.parse(h.at)).total_seconds()
    except ValueError:
        return None
    return h.egress_ok if age <= EGRESS_KEPT_S else None


def _attn(ctx: Ctx, adapters_on: bool) -> int | None:
    near = ctx.near
    if not adapters_on or presence.own(near.telegram, near.identity):
        return None
    return min(int(near.eventq.waiting_count()), ATTN_MAX)


def _reserve(ctx: Ctx) -> tuple[RsvSnap | None, QuoSnap | None]:
    try:
        return ctx.near.reserve.snapshot()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: резерв для снимка не прочитан: %s", e)
        return None, None


def build(ctx: Ctx) -> Snapshot:
    near, mem = ctx.near, ctx.mem
    _bundle(ctx)
    _cfg(ctx)
    _boot(ctx)
    plumbing = near.gwhost.plumbing()
    _contract(ctx, plumbing)
    link = near.gwhost.link()
    installed = near.updates.installed()
    adapter = near.telegram.adapter()
    adapters = (Adapter(p="telegram", handle=str(adapter.handle)[:32], name=str(adapter.name)[:64]),) \
        if adapter.on else ()
    health = ctx.store.health()
    lan_addr: str | None
    if mem.lan_mode is None:
        lan_addr = None
    else:
        # адрес шлюза в локальной сети знает только шлюз: сервер подставляет его в рецепт роутера
        lan_addr = str(plumbing.lan_addr or "") if mem.lan_mode else ""
    rsv, quo = _reserve(ctx)
    return Snapshot(bundle=mem.bundle, link_contract=mem.contract,
                    mark_status=plumbing.mark if plumbing.mark in MARKS else UNKNOWN_MARK,
                    agent_version=str(installed.version), awg_generation=int(installed.generation),
                    adapters=adapters, cfg=mem.cfg, peer_nets=_peer_nets(health), egress_ok=_egress(ctx, health),
                    lan_addr=lan_addr, boot_id=mem.boot, ts="", rev=None, rsv=rsv, quo=quo,
                    attn=_attn(ctx, adapter.on), srv_ep=None if link.peer is None else str(link.peer))


def push(ctx: Ctx) -> bool:
    """Свежий снимок — каналу: пустая дельта не уходит (это решает канал). Ответ — ушло ли что-то."""
    return ctx.near.channel.snapshot_put(build(ctx))


__all__ = ["EGRESS_KEPT_S", "MARKS", "UNKNOWN_MARK", "build", "push"]
