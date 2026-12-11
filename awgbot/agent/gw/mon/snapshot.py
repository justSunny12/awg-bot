"""snapshot.py — снимок шлюза серверу (форма — `wire/gwchan/snapshot.py`), такт `gw.mon.push`.

Инвариант: снимок собирается только из того, что уже лежит локально, — ни одного сетевого вызова. Поле с походом
наружу превратило бы сборку в периодический запрос с локального адреса — ровно тот маячок, ради избавления от
которого переписывали keepalive линка и зонд живости. Поэтому выход наружу — вердикт последнего замера, а не проба.

Откуда поля: обвязка (`bundle` — строки юнита: юнит — то, с чем скрипт обвязки стартует при каждой загрузке, агент
может не помнить, как применял документ полгода назад; пометка, адрес в локальной сети при включённом VPN-транзите,
штамп контракта линка из стоящего конфига, адрес второй стороны линка при свежем рукопожатии — `srv_ep`: по нему
сервер пишет свой новый адрес в документ слота, сам он его не знает); выпуск и поколение AWG — `updates.installed()`;
адаптеры — бот, как назвал себя после `getMe` (не назвал — пусто, а не выдуманное), и его последнее слово о связи с
мессенджером (`heard`; не узнать — поля нет); отпечатки документа —
`gw.cfg.prints(env, plumbing)`; подсети соседей и выход наружу — проверки последнего замера этого процесса (процесс ещё не мерил
— записи на диске; «старше суток — не знаю» считается от момента того, что взято: момент записи — это момент
последнего изменения замера, так что на тихом шлюзе после перезапуска до первого такта вердикт — «не знаю»);
загрузка хоста — `health.boot()` (сервер отличает «агент перезапустился» от «шлюз перезагрузился»).

Штамп контракта линка и отпечатки разделов `link` и `uplink` берутся из секретных конфигов; их читает обход
`gw.host` и отдаёт несекретными полями `gw.host.plumbing().contract`, `.link_print`, `.uplink_print` (отпечатки — у
`gw.cfg.prints(env, plumbing)`) — секретного чтения конфигов у сборки снимка нет ни здесь, ни в отпечатках документа.
Факты такта сборка читает из базы один раз и отдаёт те же отпечаткам: снимок будят коммиты соседей, и второе чтение
ради отпечатков — лишнее чтение на каждой сборке. Строки
юнита сборка читает живьём ровно один раз (`gw.host.env()`) — и для `bundle`, и для отпечатка раздела `env`: снимок
будят и коммиты соседей вне обхода, и после применения документа он обязан сразу везти новые строки, а факты такта
обновятся только следующим тактом. Не прочитались — раздел `env` в отпечатках не называется.

Чтение, которому не ответила служба хоста, — поле прежнее, удачно прочитанное этим процессом (до первого удачного —
поля нет): «не узнать» не превращается на сервере в «поле исчезло». Число ждущих событий (`attn`) — у шлюза без своего канала (администратор ещё не открыл диалог с нынешним ботом
или бот не работает — адаптер выключен); отказ его
чтения не глотается: снимок без поля сервер прочёл бы как «ждущих нет» — снимок не собирается, его соберёт
следующий повод.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.host.model import Env, Plumbing
from awgbot.agent.gw.mon import presence
from awgbot.agent.gw.mon.ctx import Ctx
from awgbot.agent.gw.mon.model import Health
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.doc import BOT_PROVIDER
from awgbot.agent.wire.gwchan.snapshot import ATTN_MAX, Adapter, PeerNetsSeen, Snapshot
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.mon")

EGRESS_KEPT_S: Final = 24 * 3600                 # вердикт выхода наружу старше — «не знаю»
MARKS: Final = ("unmarked", "confirmed", "foreign", "unconfirmed")
UNKNOWN_MARK: Final = "?"                        # пометку не узнать — прежнее слово снимка


def _bundle(ctx: Ctx) -> Env | None:
    mem = ctx.mem
    try:
        env = ctx.near.gwhost.env()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: строки юнита для снимка не прочитаны: %s", e)
        return None
    mem.bundle = {"admin_ips": " ".join(env.admin_ips), "lan_subnets": " ".join(env.lan_subnets),
                  "lan_mode": "1" if env.lan_mode else "0", "resolver": str(env.resolver or ""),
                  "peer_lan_nets": " ".join(env.peer_lan_nets)}
    mem.lan_mode = env.lan_mode
    return env


def _contract(ctx: Ctx, plumbing: Plumbing) -> None:
    """Штамп договора линка — несекретное поле обхода `gw.host` (`Plumbing.contract`); не узнан этим тактом —
    прежний, удачно прочитанный этим процессом."""
    if plumbing.contract is not None:
        ctx.mem.contract = str(plumbing.contract)


def _cfg(ctx: Ctx, env: Env | None, plumbing: Plumbing) -> None:
    try:
        ctx.mem.cfg = ctx.near.cfg.prints(env, plumbing)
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


def _attn(ctx: Ctx) -> int | None:
    near = ctx.near
    if presence.own(near.telegram, near.identity):
        return None
    return min(int(near.eventq.waiting_count()), ATTN_MAX)



def build(ctx: Ctx) -> Snapshot:
    near, mem = ctx.near, ctx.mem
    plumbing = near.gwhost.plumbing()
    _cfg(ctx, _bundle(ctx), plumbing)
    _boot(ctx)
    _contract(ctx, plumbing)
    link = near.gwhost.link()
    installed = near.updates.installed()
    adapter = near.telegram.adapter()
    adapters = (Adapter(p=BOT_PROVIDER, handle=str(adapter.handle)[:32], name=str(adapter.name)[:64],
                        heard=adapter.heard),) if adapter.on else ()
    health = mem.last if mem.last is not None else ctx.store.health()
    lan_addr: str | None
    if mem.lan_mode is None:
        lan_addr = None
    else:
        # адрес шлюза в локальной сети знает только шлюз: сервер подставляет его в рецепт роутера
        lan_addr = str(plumbing.lan_addr or "") if mem.lan_mode else ""
    return Snapshot(bundle=mem.bundle, link_contract=mem.contract,
                    mark_status=plumbing.mark if plumbing.mark in MARKS else UNKNOWN_MARK,
                    agent_version=str(installed.version), awg_generation=int(installed.generation),
                    adapters=adapters, cfg=mem.cfg, peer_nets=_peer_nets(health), egress_ok=_egress(ctx, health),
                    lan_addr=lan_addr, boot_id=mem.boot, ts="", rev=None,
                    attn=_attn(ctx), srv_ep=None if link.peer is None else str(link.peer))


def push(ctx: Ctx) -> bool:
    """Свежий снимок — каналу: пустая дельта не уходит (это решает канал). Ответ — ушло ли что-то. В сессии
    сопряжения канал снимок не шлёт — и собирать его незачем (сборка — чтения службы хоста; коммиты сопряжения будят
    такт часто); состояние канала не узнать — собирать, как обычно."""
    try:
        joining = ctx.near.channel.state().joining
    except Exception as e:                                # noqa: BLE001 — не узнать: решит канал
        log.info("gateway: состояние канала для снимка не прочитано: %s", e)
        joining = False
    if joining:
        return False
    return ctx.near.channel.snapshot_put(build(ctx))


__all__ = ["EGRESS_KEPT_S", "MARKS", "UNKNOWN_MARK", "build", "push"]
