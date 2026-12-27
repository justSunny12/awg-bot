"""engine.py — доступ целиком: развёрнут ли, спит ли до перезапуска, включён ли, работает ли; самопроверка
обвязки; развёртывание; выключатель; числа автомата.

Два слоя намеренно разные по природе: самопроверка (есть ли чем маршрутизировать) холодная, выключатель —
горячий. Самопроверка — из памяти: к службе хоста идут шаг старта, вызов после обновления списков и
развёртывания и перепроверка отрицательного вердикта по сроку (60 → 120 → 240 → 300 с). Асимметрия
намеренная: ложное «не работает» молча выключает доступ всем, а ложное «работает» ловит зонд такта.

Обвязка без полного набора средств «работает» ровно до первого пакета: правила соберутся, наборы
наполнятся, а трафик включённого устройства не выйдет с хоста или не вернётся в туннель. Поэтому слой
проверяется делом: таблица транзита у службы хоста (на виртуализации уровня ОС ядро её не примет),
резолвер и его сборка с наборами nftables, его юнит, линк обвязки, маршрут каждой подсети пользователей
через её интерфейс (не просто «есть»: маршрут мимо интерфейса уводит ответы в никуда) и маскарад подсети в
таблице файервола (порт `Nat`). «Не узнать» — `unknown`, а не «сломано».
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing._core import SYNC_JOB, Core
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import window
from awgbot.agent.routing.model import Deploy, Engine, Monitor, SelfcheckCode, WhyOff
from awgbot.agent.routing.store import LINK_OK
from awgbot.core.route.model import HostParams
from awgbot.proto.types import Addr4, IfName, Net4, Seconds

log = logging.getLogger("awgbot.agent.routing")

BAD_TTL_S: Final = 60.0                  # первая перепроверка отрицательного вердикта
BAD_TTL_MAX_S: Final = 300.0             # потолок отступа

Verdict = tuple[bool, SelfcheckCode | None, Net4 | None]


def check(c: Core, link: str) -> Verdict:
    """Самопроверка обвязки делом, без памяти: каждый слой у службы хоста."""
    ifaces = c.peers.ifaces()
    try:
        facts = c.host.facts(link, [str(i.subnet) for i in ifaces])
    except HostRefused as e:
        log.warning("routing: факты обвязки не прочитаны: %s", e)
        return False, "unknown", None
    if not facts.ip:
        return False, "no_ip", None
    try:
        c.host.state()
    except HostRefused as e:
        if e.refusal.code == "failed":
            return False, "no_table", None
        return False, "unknown", None
    if not facts.dnsmasq:
        return False, "no_dnsmasq", None
    if not facts.nftset:
        return False, "no_nftset", None
    if not facts.link:
        return False, "no_link", None
    if len(facts.subnets) != len(ifaces):
        return False, "subnets", None
    for iface, route in zip(ifaces, facts.subnets):
        net = Net4(str(iface.subnet))
        if not route.present:
            return False, "no_route", net
        if route.dev != iface.name:
            return False, "route_astray", net
        covered = c.nat.get().covers(net)
        if covered is None:
            return False, "unknown", None
        if not covered:
            return False, "no_nat", net
    if not facts.resolver_unit:
        return False, "no_resolver_unit", None
    return True, None, None


def selfcheck(c: Core, *, force: bool = False) -> Verdict:
    link = c.slots.base_link()
    if link is None:
        return False, None, None
    memo = c.mem.selfcheck
    now = c.monotonic()
    if memo is not None and not force and not c.mem.recheck:
        verdict, at, streak = memo
        ttl = min(BAD_TTL_S * 2 ** max(0, streak - 1), BAD_TTL_MAX_S)
        if verdict[0] or now - at < ttl:
            return verdict
    got = check(c, str(link))
    if got[1] == "unknown" and memo is not None and memo[0][0]:
        # «не узнать» — не «сломано»: прежнее «работает» остаётся, перепроверка — следующим вызовом
        if not c.mem.unknown_told:
            log.warning("routing: самопроверка обвязки не узнана — остаётся прежний вердикт «работает»")
            c.mem.unknown_told = True
        return got if force else memo[0]
    c.mem.unknown_told = False
    c.mem.recheck = False
    prev = memo[0] if memo is not None else None
    streak = 0 if got[0] else (memo[2] if memo is not None else 0) + 1
    c.mem.selfcheck = (got, now, streak)
    if prev != got:
        # смена вердикта, а не каждая проверка: иначе строка отказа сыпалась бы вечно
        if not got[0]:
            log.warning("routing: доступ через шлюзы неактивен — слой %s %s", got[1], got[2] or "")
        elif prev is not None:
            log.info("routing: доступ через шлюзы снова активен")
            # правила и наборы ставит сверка, а до своего срока она ждала бы минуты: доступ уже «работает», а
            # трафик шёл бы мимо шлюза
            c.timer.wake(SYNC_JOB)
    return got


def invalidate(c: Core) -> None:
    """Окружение изменилось нашими руками (списки, развёртывание): следующий вызов перепроверяет у службы хоста.
    Вердикт не стирается: пустая память пошла бы к хосту из чтений, которые обещают обходиться без него, а ответ
    «не узнать» затёр бы «работает»."""
    c.mem.recheck = True


def available(c: Core) -> bool:
    """Обвязка развёрнута, линк известен процессу и самопроверка прошла (выключатель — отдельно)."""
    return selfcheck(c)[0]


def passing(c: Core) -> bool:
    """Трафик проходит по последнему замеру такта живости; замера ещё не было — не проходит. Одно определение
    для администратора (`Engine.passing`) и для субъекта (`Subject.state`): иначе они разошлись бы во мнении."""
    return c.store.get(LINK_OK) == "1"


def deploying(c: Core, running: bool) -> bool:
    """Обвязка разворачивается — кем бы ни начато: своим развёртыванием (`running` — его запись идёт) либо после
    восстановления из копии (порт `Provisioning` закрывает секунды между стартом агента и приёмом развёртывания).
    Одно определение для администратора (`Engine.why`) и для субъекта: слой ещё ставится, и «самопроверка не прошла»
    была бы ложной тревогой."""
    return running or c.provisioning.get().pending()


def engine(c: Core, deploy: Deploy | None = None) -> Engine:
    """Доступ целиком; `deploy` — запись развёртывания (её читает `deploy.py`: модуль ниже по зависимости)."""
    link = c.slots.base_link()
    awake = link is not None
    provisioned = awake or c.mem.provisioned
    enabled = c.on()
    layer: SelfcheckCode | None = None
    net: Net4 | None = None
    why: WhyOff | None = None
    running = deploy is not None and deploy.state == "running"
    if not provisioned:
        why = "provisioning" if deploying(c, running) else "not_provisioned"
    elif not enabled:
        why = "disabled"
    elif not awake:
        # развёрнута, а линк обвязки ещё не записан
        why = "provisioning" if deploying(c, running) else "not_provisioned"
    elif not act_mod.cands(c):
        why = "no_slots"
    else:
        ok, layer, net = selfcheck(c)
        if not ok:
            # после восстановления из копии линк обвязки уже задан, а слой ещё разворачивается
            why = "provisioning" if deploying(c, running) else "selfcheck"
    return Engine(provisioned=provisioned, awake=awake, enabled=enabled, working=why is None, why=why,
                  layer=layer if why == "selfcheck" else None, net=net if why == "selfcheck" else None,
                  passing=passing(c), deploy=deploy)


def host_params(c: Core) -> HostParams | None:
    """Значения обвязки хоста — чтением договоров владельцев: подсеть и имя основного интерфейса (`peers`),
    адреса DNS в конфигах его устройств (`resolver.dns_for` — без похода к службе хоста) и адрес резолвера
    администратора (`resolver`). Адрес администратора —
    проверенный (`admin_addr`: частный и вне подсетей пользователей, иначе умолчание), а не сырой из
    настройки: из-под перехвата выводится тот адрес, на котором резолвер стоит. Основного интерфейса нет —
    `None`."""
    main = next((i for i in c.peers.ifaces() if i.role == "main"), None)
    if main is None:
        return None
    dns = c.resolver.dns_for(IfName(str(main.name)))
    return HostParams(subnet=Net4(str(main.subnet)), dns1=Addr4(str(dns.dns1)),
                      dns2=None if dns.dns2 is None else Addr4(str(dns.dns2)),
                      admin_dns=Addr4(str(c.resolver.admin_addr())), iface=IfName(str(main.name)))


def host_put(c: Core) -> bool:
    """Значения обвязки — службе хоста (`route.host_put`): тот же образ хост не трогает, поэтому слать можно
    на каждом поводе. Узнать нечего — `False` без похода."""
    params = host_params(c)
    if params is None:
        if not c.mem.no_main:                      # раз на пропажу интерфейса, а не каждый такт
            log.warning("routing: основного интерфейса нет — значения обвязки службе хоста не отправлены")
        c.mem.no_main = True
        return False
    c.mem.no_main = False
    return c.host.host_put(params)


def monitor(c: Core) -> Monitor:
    return Monitor(probe=Seconds(c.probe_seconds()), window=c.window_size(), need=window.fail_need(c),
                   auto=c.failover(), min_interval=Seconds(60 * c.min_interval()),
                   standby_probe=Seconds(60 * c.standby_minutes()), idle_probe=Seconds(int(c.idle_seconds())))


__all__ = ["available", "check", "deploying", "engine", "host_params", "host_put", "invalidate", "monitor", "passing",
           "selfcheck"]
