"""build.py — сборка модуля routing (сервер; шлюз модуль не собирает).

    routing_nat: Bind[routing_needs.Nat] = Bind("routing.nat")
    routing_provisioning: Bind[routing_needs.Provisioning] = Bind("routing.provisioning")
    routing = routing_build.build(base, host=routing_core.Core(host), users=users.api, devices=devices.api,
                                  slots=slots.api, resolver=resolver.api, peers=peers.api, configs=configs.api,
                                  health=health.api, mail=mail.api, nat=routing_nat, provisioning=routing_provisioning,
                                  net=routing_net.Web())
    …
    slots_traffic.put(routing_serves.Traffic(routing.api))            # порт `slots.Traffic`
    slots_policy.put(routing_serves.Policy(routing.api))              # порт `slots.Policy`
    traffic_links.put(routing_serves.Links(routing.api))              # порт `traffic.Links`
    # перечни `devices.Lifecycle`, `users.Dependents` — routing_serves.Lifecycle, routing_serves.Dependents
    routing_nat.put(firewall_serves.Nat(firewall.api))
    routing_provisioning.put(backups_serves.Provisioning(backups.api))              
Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `route.*`, ожидание задания
  развёртывания и чтение таблицы учёта `fw.acct_get` диагностике; у `Core` есть `monotonic`; тестам — по
  протоколу `_host.Host`);
- `users` — профиль администратора (`admin`), профили (`list`, `get`), кому сказать (`person`);
- `devices` — все записи (`all`: владелец, держатель, слот шлюза, пара, видимость, адрес), пара записи (`pair`;
  зовётся и в транзакции рождения двойника из исполнения `Lifecycle`);
- `slots` — слоты (`list`: линк, замена, пригодность, VPN-транзит), линк обвязки
  (`base_link`; запись после развёртывания — `base_link_put`), рукопожатие и счётчики линка слота (`link_state`), фиды (`feeds`, `feeds_put`);
- `resolver` — адреса своего резолвера пользователей (`users().listen`) — досеву; выдаваемые адреса DNS
  (`users().dns1`, `dns2`) и адрес резолвера администратора (`admin_addr`) — значениям обвязки хоста;
- `peers` — подсети пользователей и интерфейсы (`ifaces`), рукопожатие линка обвязки (`link_live`), адреса
  линка обвязки диагностике (`live_addrs`);
- `configs`, `mail` — адрес сервера и почтовые хосты в запретном списке (`server_host`, `box`); период
  поддержания связи линка развёртыванию (`configs.keepalive`);
- `health` — номер загрузки хоста (`boot`) — холодному старту;
- `nat` — место своего порта: берётся в такте и операциях, не при сборке;
- `provisioning` — место своего порта `Provisioning` (идёт ли развёртывание обвязки после восстановления из
  копии): берётся в ответе `engine`, не при сборке;
- `net` — порт сети (`_net.Web()`; тестам — по протоколу `_net.Net`): `fetch(url) -> (тело | None, текст
  ошибки, код HTTP; 0 — ответа не было)`, `ask(server, domain, timeout) -> bool` (A-запрос досева: в ответе
  есть адреса);
- `monotonic` — монотонные часы (окно досева, сроки зондов резервных слотов, улики); `spread` — разброс сроков
  (`common.backoff.jitter`; тестам — свой); `sleep` — пауза диагностики между двумя чтениями учёта трафика
  (`model.DOCTOR_PAUSE_S`; тестам — своя, без ожидания по часам).

Модуль объявляет ядру такты (в этом порядке): `routing.liveness` (`Every(app.routing.probe_seconds)`,
пересчёт при её правке; сдвиг до 9 с, сеть; будится коммитом `slots`: слоты приходят и уходят),
`routing.lists` (`Every(900)`, первый — на старте, сдвиг до 180 с, сеть; поход —
по сроку `routing_lists_next`, а при пустом кэше — сразу), `routing.feeds` (период `monitor`, сеть, сдвиг до
60 с; будится коммитом `slots`), `routing.sync` (период `monitor`, первый — на старте; будится коммитами `users`,
`devices`, `slots`), `routing.host` (период `monitor`; будится коммитами и настройками `peers`, `resolver`: значения
обвязки хоста — `route.host_put`), `routing.provision` (`OnStart` и побудка приёма развёртывания: доводит запись
`routing_deploy` до одного события исхода); шаги старта `routing.host` (то же и самопроверка обвязки один раз) и
`routing.cold_start`; `routing.grants_told` (`OnStart` — доделать просроченное; дальше просыпается к сроку,
который вернул ход, и будится выдачей `grants_put`: слово о разрешении — итогом серии касаний); шаг слияния восстанавливаемой копии (`_merge.py`); замечания (`remarks.RANKS`); логическое имя `routing.apply_told`;
реакцию на правку `app.routing.enabled` руками (сверка). Таблицы — `store/schema.py` (база роли несёт
`clients`, `devices`: внешние ключи); ключи — `st_routing`.

Слова: ручное переключение (`switch`), уход слота, холодный старт и первый выбор несущего тактом трафик
перекладывают молча — `evt_regionalRouting_gateway_switched` у них нет.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Final

from awgbot.agent.configs import api as configs_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import Every, Job, OnStart, Period, When
from awgbot.agent.kernel.wiring import Base, Bind, Built, Remark, Start
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.routing import _merge, deploy, engine, feeds, lists, remarks as rt_remarks, sync
from awgbot.agent.routing._core import SYNC_JOB, Core
from awgbot.agent.routing._crew import Crew
from awgbot.agent.routing._host import Host
from awgbot.agent.routing._net import Net
from awgbot.agent.routing.access import told
from awgbot.agent.routing.api import Api
from awgbot.agent.routing.needs import Nat, Provisioning
from awgbot.agent.routing.events import ONCE
from awgbot.agent.routing.live import coldstart
from awgbot.agent.routing.live import tick as live_tick
from awgbot.agent.routing.model import ENABLED, PROBE_SECONDS
from awgbot.agent.routing.ops import Routing
from awgbot.agent.routing.store import MODULE, Store
from awgbot.agent.slots import api as slots_api
from awgbot.agent.users import api as users_api
from awgbot.common.backoff import jitter
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.routing")

NAME: Final = MODULE
LIVENESS_JOB: Final = "routing.liveness"
LISTS_JOB: Final = "routing.lists"
FEEDS_JOB: Final = "routing.feeds"
HOST_JOB: Final = "routing.host"
PROVISION_JOB: Final = deploy.JOB
GRANTS_TOLD_JOB: Final = told.JOB
LIVENESS_JITTER_S: Final = 9             # 30 % наименьшего периода замера (30 с)
LISTS_EVERY_S: Final = 900
LISTS_JITTER_S: Final = 180              # 20 %
FEEDS_JITTER_S: Final = 60


def build(base: Base, *, host: Host, users: users_api.Api, devices: devices_api.Api, slots: slots_api.Api,
          resolver: resolver_api.Api, peers: peers_api.Ifaces, configs: configs_api.Api, health: health_api.Api,
          mail: mail_api.Api, nat: Bind[Nat], provisioning: Bind[Provisioning], net: Net,
          monotonic: Callable[[], float] = time.monotonic,
          spread: Callable[[float], float] = jitter,
          sleep: Callable[[float], None] = time.sleep) -> Built[Api]:
    core = Core(conf=base.conf, store=Store(base.kernel, strict=base.strict), host=host, clock=base.clock,
                events=base.events, timer=base.timer, role=base.role, users=users, devices=devices, slots=slots,
                resolver=resolver, peers=peers, configs=configs, health=health, mail=mail, nat=nat, net=net,
                provisioning=provisioning, crew=Crew(base.halt), monotonic=monotonic, spread=spread, sleep=sleep)
    ops = Routing(core)

    def guarded(what: str, fn: Callable[[], object]) -> Callable[[], Moment | None]:
        def run() -> Moment | None:
            try:
                fn()
            except (HostRefused, ApiError) as e:
                log.warning("routing: %s: %s", what, e)
            return None
        return run

    def liveness() -> Moment | None:
        return live_tick.tick(core)

    def every() -> When:
        return Every(int(base.conf.get(PROBE_SECONDS)))

    def react() -> None:
        try:
            sync.reconcile(core)
        except (HostRefused, ApiError) as e:
            log.warning("routing: сверка после правки выключателя: %s", e)

    def remarks() -> tuple[Remark, ...]:
        return rt_remarks.remarks(core)

    put_host = guarded("значения обвязки", lambda: engine.host_put(core))

    check_once = guarded("самопроверка обвязки", lambda: engine.selfcheck(core))

    def host_start() -> None:
        put_host()
        # память самопроверки — с шага старта: чтения доступа обещают обходиться без хоста
        check_once()

    return Built[Api](NAME, Api, ops,
                      jobs=(Job(LIVENESS_JOB, every, liveness, network=True, jitter=LIVENESS_JITTER_S,
                                rethink=(PROBE_SECONDS,), wake=("slots",)),
                            # на старте: при пустом кэше (свежая установка, переход с 4.2.x) списки качаются
                            # сразу, а не через полный период
                            Job(LISTS_JOB, Every(LISTS_EVERY_S), guarded("общие списки", lambda: lists.tick(core)),
                                network=True, jitter=LISTS_JITTER_S, at_start=True),
                            Job(FEEDS_JOB, Period("monitor"), guarded("фиды", lambda: feeds.tick(core)),
                                network=True, jitter=FEEDS_JITTER_S, wake=("slots",)),
                            Job(SYNC_JOB, Period("monitor"), guarded("сверка", lambda: sync.tick(core)),
                                wake=("users", "devices", "slots"), at_start=True),
                            Job(HOST_JOB, Period("monitor"), put_host,
                                wake=("peers", "resolver")),
                            # на старте (запись развёртывания пережила перезапуск агента) и по побудке приёма
                            Job(PROVISION_JOB, OnStart(), lambda: deploy.tick(core), late="run", acts="host"),
                            # своего расписания нет: срок записи и выдача будят его сами; на старте — записи,
                            # чей срок вышел, пока агент стоял. Опоздавший ход не пропускается — слово потерялось бы
                            Job(GRANTS_TOLD_JOB, OnStart(), lambda: told.tick(core), late="run")),
                      starts=(Start(HOST_JOB, host_start),
                              Start("routing.cold_start", lambda: coldstart.start(core))),
                      remarks=remarks, once=ONCE, setting_reacts={ENABLED.key: react},
                      merge={"main": lambda m: _merge.step(core.store, m)})


__all__ = ["FEEDS_JOB", "GRANTS_TOLD_JOB", "HOST_JOB", "LISTS_JOB", "LIVENESS_JOB", "NAME", "PROVISION_JOB", "SYNC_JOB", "build"]
