"""series.py — серии тревог монитора: линк, выход наружу, обвязка, VPN-транзит, ядра, питание, температура.

Правило серии — `health.model.Streak` (одно с ресурсами хоста): тревога после N плохих замеров подряд, отбой после
N хороших при взведённой; «взведено» ставит доставка (`events.acks`). Замера нет (`None`) — счётчики стоят: «не
смог посмотреть» — не норма и не отказ. У обвязки и VPN-транзита замера нет и тогда, когда шаг прошёл, но по группе
ничего не узнано (`rule.measured`): служба хоста молчит `alert_streak` тактов — отбоя взведённой тревоги нет.
Замера обвязки нет и тогда, когда такт застал её первый прогон (`gw.host` зовёт юнит `activating`: после загрузки или
ручного перезапуска посреди прогона, где systemd обнуляет счётчик своих перезапусков): таблица и цепочки посреди
прогона — не итог. Прогон после отказа (`retrying`) — замер, и плохой: «🚑» в паузе перед самоперезапуском счётчик не
обнуляет, и тревога о падающей обвязке не сменяется отбоем от того, что такт перевыставил её в паузе.

Отказ линка — громкий и с короткой серией: шлюз существует ради линка, и час тишины здесь равен часу
неработающего РФ-доступа у всех; звук решает настройка «простой со звуком» (выключена — та же тревога по тихим
часам, вариант `calm`). Выход наружу для РФ-доступа равносилен лежащему линку — та же короткая серия своей
настройкой. VPN-транзит отдельно и не критично: тишина в пустой локальной сети или упавший резолвер — не «РФ-доступ
у всех лёг». Ядра без модуля стреляют только на перезагрузке. Питание — короткая серия (`POWER_STREAK`). Прочие —
длиной `health.alert_streak()`.

Хвост «РФ-доступ у пользователей не работает» (`rf_down`) — только если шлюз нёс трафик (роль слота активная) и
сервер не сказал, что есть другой шлюз, на который он мог переключиться.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from awgbot.agent.gw.host.model import Link, UnitState
from awgbot.agent.gw.lan.model import Transit
from awgbot.agent.gw.model import Check
from awgbot.agent.gw.mon import hw, rule
from awgbot.agent.gw.mon.ctx import Ctx
from awgbot.agent.gw.mon.model import (EGRESS_ALERT_STREAK, LINK_ALERT_LOUD, LINK_ALERT_STREAK, POWER_STREAK,
                                       TEMP_ALERT_C, Series)
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto import events_load
from awgbot.proto.errors import ApiError
from awgbot.proto.events import (evt_gateway_link_down, evt_gateway_link_up, evt_gateway_plumbing_broken,
                                 evt_gateway_plumbing_restored, evt_gateway_transit_broken,
                                 evt_gateway_transit_restored, evt_gateway_uplink_down, evt_gateway_uplink_up,
                                 evt_health_kernel_module_missing, evt_health_kernel_module_restored,
                                 evt_health_overheat, evt_health_overheat_cleared, evt_health_power_low,
                                 evt_health_power_restored)

log = logging.getLogger("awgbot.agent.gw.mon")

# нить серии — по записи её отбоя (у тревоги и отбоя серии нить одна)
_THREAD_OF: dict[Series, str] = {
    "link": evt_gateway_link_up, "egress": evt_gateway_uplink_up, "plumbing": evt_gateway_plumbing_restored,
    "lan": evt_gateway_transit_restored, "kernels": evt_health_kernel_module_restored,
    "power": evt_health_power_restored, "temp": evt_health_overheat_cleared,
}


@dataclass(frozen=True)
class Seen:
    """Замер одного такта для серий. `lan_read` — шаг VPN-транзита прошёл (иначе его серия стоит; шаг прошёл, а
    транзит не прочитан — серию останавливает `rule.measured`). `unit` — юнит обвязки словом `gw.host` того же
    обхода (`Plumbing.unit`)."""
    link: Link
    checks: tuple[Check, ...]
    egress_ok: bool | None
    hw: hw.Read
    transit: Transit | None
    lan_read: bool
    unit: UnitState


def _step(ctx: Ctx, s: Series, bad: bool | None, need: int) -> str | None:
    """Шаг серии: что пора сказать (`high`, `recovered`, `None`). Счётчики пишутся до выпуска: доставка при выпуске
    перечитывает запись и ставит «взведено» поверх. Ждущее слово, которое на краю серии перестало быть правдой,
    шаг снимает сам (нить серии) — сказать при этом нечего."""
    streak, armed = ctx.store.series(s)
    now, word = streak.step(bad, armed, max(1, need))
    if now != streak:
        ctx.store.series_put(s, now)
    if word == "stale":
        ctx.events.withdraw(events_load.thread_key(_THREAD_OF[s]))
        return None
    return word


def _rf_down(ctx: Ctx) -> bool:
    try:
        srv = ctx.near.channel.server()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: что сказал сервер о себе — не прочитано: %s", e)
        return False
    return srv.role == "active" and srv.standby is not True


def run(ctx: Ctx, seen: Seen) -> None:
    """Серии одного такта — событиями очереди (в транзакции записи монитора, вместе со счётчиками)."""
    conf, near, emit = ctx.conf, ctx.near, ctx.events.emit
    streak = near.health.alert_streak()
    host = ctx.hostname()

    link = seen.link
    word = _step(ctx, "link", None if link.handshake == "unknown" else not link.alive, int(conf.get(LINK_ALERT_STREAK)))
    if word == "high":
        emit(evt_gateway_link_down, "loud" if conf.get(LINK_ALERT_LOUD) else "calm",
             {"rf_down": True} if _rf_down(ctx) else {})
    elif word == "recovered":
        emit(evt_gateway_link_up, "", {})

    word = _step(ctx, "egress", None if seen.egress_ok is None else seen.egress_ok is False,
                 int(conf.get(EGRESS_ALERT_STREAK)))
    if word == "high":
        emit(evt_gateway_uplink_down, "", {"rf_down": True} if _rf_down(ctx) else {})
    elif word == "recovered":
        emit(evt_gateway_uplink_up, "", {"host": host})

    broken = rule.plumbing_broken(seen.checks)
    plumbing = None if seen.unit == "activating" else rule.measured(rule.plumbing_group(seen.checks))
    word = _step(ctx, "plumbing", plumbing, streak)
    if word == "high":
        emit(evt_gateway_plumbing_broken, "", {"checks": [rule.check_field(c) for c in broken[:rule.ALERT_CHECKS]]})
    elif word == "recovered":
        emit(evt_gateway_plumbing_restored, "", {})

    lan = rule.lan_broken(seen.checks)
    word = _step(ctx, "lan", rule.measured(rule.lan_group(seen.checks)) if seen.lan_read else None, streak)
    if word == "high":
        emit(evt_gateway_transit_broken, "", {"checks": [rule.check_field(c) for c in lan[:rule.ALERT_CHECKS]]})
    elif word == "recovered":
        subnet = seen.transit.subnet if seen.transit is not None else None
        emit(evt_gateway_transit_restored, "", {"host": host, "subnet": str(subnet)} if subnet else {"host": host})

    missing = seen.hw.kernels_missing
    word = _step(ctx, "kernels", None if missing is None else missing > 0, streak)
    if word == "high":
        emit(evt_health_kernel_module_missing, "", {"kernels": list(seen.hw.shown.kernels_missing)})
    elif word == "recovered":
        emit(evt_health_kernel_module_restored, "", {})

    power = hw.power_now(seen.hw)
    word = _step(ctx, "power", None if power is None else bool(power), POWER_STREAK)
    if word == "high":
        emit(evt_health_power_low, "", {"flags": list(power or ())})
    elif word == "recovered":
        emit(evt_health_power_restored, "", {})

    temp_mc = seen.hw.shown.temp_mc
    word = _step(ctx, "temp", None if temp_mc is None else temp_mc / 1000 >= int(conf.get(TEMP_ALERT_C)), streak)
    if word == "high" and temp_mc is not None:
        # градусы — целым, как их показывали слова
        emit(evt_health_overheat, "", {"temperature": round(temp_mc / 1000)})
    elif word == "recovered":
        emit(evt_health_overheat_cleared, "", {})


__all__ = ["Seen", "run"]
