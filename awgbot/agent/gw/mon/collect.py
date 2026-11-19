"""collect.py — замер шлюза: обход обвязки и шаги модулей области, железо, выход наружу, сводные проверки.

Такт (`tick`) и «обновить сейчас» (`refresh`) — одной транзакцией базы: обход обвязки (`gw.host.probe`) и факты
такта (`gw.host.observed`) → SSH-доступ следует за портом (`gw.sshaccess.follow` по таблице того же обхода — второго
чтения нет; до сбора проверок, чтобы замер не называл «не прошло» то, что ещё не пробовали) → VPN-транзит
(`gw.lan.observe`) → сервисы (`gw.svc.observe`) → свои списки (`gw.own.observe`) → резерв (`gw.reserve.observe`) →
железо и выход наружу → сохранить → серии тревог (только такт). Было три коммита за такт — на флеш шлюза это три
fsync каждые три минуты; стал один.

Шаг соседа, которому не ответила служба хоста или который отказал, — строка журнала: замер идёт дальше без его
проверок, а серия, которую он кормит (VPN-транзит), стоит — «не узнать» не значит «в порядке».

Живой замер без сохранения (`state(live)` по устаревшему замеру) обходит обвязку и пробует выход наружу заново, а
проверки групп, которые снимают шаги соседей с записью (SSH, VPN-транзит, сервисы, свои списки, резерв), берёт из
последнего сохранённого замера: чтение ничего не пишет.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Final

from awgbot.agent.gw.host.model import Link, Probe, Stale
from awgbot.agent.gw.lan.model import Transit
from awgbot.agent.gw.mon import hw, rule, series
from awgbot.agent.gw.mon.ctx import Ctx
from awgbot.agent.gw.mon.model import Check, EgressBy, Group, Health, Note
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.mon")

NEIGHBOUR_GROUPS: Final[frozenset[Group]] = frozenset({"ssh", "lan", "svc", "own", "rsv"})


@dataclass(frozen=True)
class Taken:
    health: Health
    stale: Stale


def _egress_check(ok: bool, ms: float | None, by: EgressBy) -> Check:
    if by == "traffic":
        return Check("egress", ok, note=Note("by_traffic"))
    if ok and ms is not None:
        return Check("egress", ok, note=Note("by_probe", number=int(round(ms))))
    return Check("egress", ok)


def _measure_egress(ctx: Ctx, link: Link) -> tuple[bool, float | None, EgressBy]:
    try:
        own = ctx.near.channel.traffic()
        own_rx, own_tx = int(own.rx), int(own.tx)
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: собственные байты канала не прочитаны: %s", e)
        own_rx = own_tx = 0

    def minus(rx: int, tx: int) -> tuple[int, int]:
        # ответ канала серверу иначе сошёл бы за ответы из интернета, ушедшие пользователям
        return rx - own_rx, tx - own_tx

    return ctx.egress.verdict(int(link.rx), int(link.tx), minus)


def _ordered(host: tuple[Check, ...], ssh: tuple[Check, ...]) -> list[Check]:
    """Проверки обвязки, затем SSH-доступа, затем линк — порядок строк «🩺 Здоровье» и тревоги обвязки."""
    link = [c for c in host if c.code == "link"]
    return [c for c in host if c.code != "link"] + list(ssh) + link


def _health(ctx: Ctx, checks: list[Check], ok: bool, ms: float | None, by: EgressBy) -> Health:
    checks.append(_egress_check(ok, ms, by))
    return Health(fresh=True, checks=tuple(checks), egress_ok=ok, egress_ms=None if ms is None else max(0, int(ms)),
                  egress_by=by, problems=rule.problems(checks), at=ctx.clock.moment())


def _step(what: str, e: Exception) -> None:
    log.warning("шлюз: %s в замере не прошёл: %s", what, e)


def take(ctx: Ctx, *, alerts: bool) -> Taken:
    """Замер с сохранением фактов всех модулей шлюза; `alerts` — двигать серии тревог (такт)."""
    near = ctx.near
    with ctx.mem.lock, ctx.store.tx():
        probe: Probe = near.gwhost.probe()
        link = near.gwhost.observed(probe)
        try:
            _followed, ssh = near.sshaccess.follow(probe.table)
        except (HostRefused, ApiError) as e:
            _step("SSH-доступ", e)
            ssh = ()
        checks = _ordered(probe.checks, ssh)
        transit: Transit | None = None
        lan_read = True
        lan: tuple[Check, ...] = ()
        try:
            transit, lan = near.lan.observe(probe)
        except (HostRefused, ApiError) as e:
            _step("VPN-транзит", e)
            lan_read = False
        svc: tuple[Check, ...] = ()
        try:
            _smb, svc = near.svc.observe()
        except (HostRefused, ApiError) as e:
            _step("сервисы соседних сетей", e)
        own: tuple[Check, ...] = ()
        try:
            _own, own = near.own.observe()
        except (HostRefused, ApiError) as e:
            _step("свои списки", e)
        rsv: tuple[Check, ...] = ()
        try:
            rsv = near.reserve.observe()
        except (HostRefused, ApiError) as e:
            _step("резерв", e)
        got = hw.read(near.health, ctx.static, hostname=ctx.hostname(), at=ctx.clock.moment())
        checks += [*rsv, hw.module_check(got), *lan, *svc, *own]
        ok, ms, by = _measure_egress(ctx, link)
        health = _health(ctx, checks, ok, ms, by)
        ctx.store.health_put(health)
        ctx.store.hardware_put(got.shown)
        if alerts:
            series.run(ctx, series.Seen(link=link, checks=health.checks, egress_ok=ok, hw=got, transit=transit,
                                        lan_read=lan_read))
    return Taken(health=health, stale=probe.stale)


def live(ctx: Ctx) -> Health:
    """Живой замер без сохранения (см. шапку)."""
    near = ctx.near
    with ctx.mem.lock:
        probe = near.gwhost.probe()
        stored = ctx.store.health()
        # проверки, которые даёт сам обход (маскарад к роутеру — группы `svc`), — живые, сохранённые не повторяются
        mine = {c.code for c in probe.checks}
        kept = tuple(c for c in (stored.checks if stored is not None else ())
                     if c.group in NEIGHBOUR_GROUPS and c.code not in mine)
        checks = _ordered(probe.checks, tuple(c for c in kept if c.group == "ssh"))
        got = hw.read(near.health, ctx.static, hostname=ctx.hostname(), at=ctx.clock.moment())
        checks += [*(c for c in kept if c.group == "rsv"), hw.module_check(got),
                   *(c for c in kept if c.group in ("lan", "svc", "own"))]
        ok, ms, by = _measure_egress(ctx, probe.link)
        return _health(ctx, checks, ok, ms, by)


def fresh(h: Health, fresh_now: bool) -> Health:
    return replace(h, fresh=fresh_now)


__all__ = ["NEIGHBOUR_GROUPS", "Taken", "fresh", "live", "take"]
