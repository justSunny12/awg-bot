"""build.py — сборка модуля firewall (сервер; на шлюзе половину `Inbound` исполняет сторона `gw.sshaccess`).

    firewall_sshd: Bind[firewall_needs.Sshd] = Bind("firewall.sshd")
    firewall = firewall_build.build(base, host=firewall_core.Core(host), devices=devices.api, peers=peers.api,
                                    resolver=resolver.api, slots=slots.api, sshd=firewall_sshd,
                                    names=firewall_net.Dns())
    …
    routing_nat.put(firewall_serves.Nat(firewall.api))                  # порт `routing.Nat`
    slots_filter.put(firewall_serves.Filter(firewall.api))               # порт `slots.Filter`
    firewall_sshd.put(sshaccess_serves.Sshd(sshaccess.api))              # порт `firewall.Sshd`

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `fw.host_*`, `route.default_devs`,
  `host.fw_rivals`; тестам — по протоколу `_host.Host`);
- `devices` — адреса устройств администратора (`admin_addresses`);
- `peers` — интерфейсы и подсети пользователей (`ifaces`), открытое конфигов каталога AWG (`heads`: порты);
- `resolver` — резолвер администратора (`admin_state`: адрес, поставлен ли, без пробы; не узнать — адрес принятой таблицы);
- `slots` — линки слотов и заявок (`fw_links`), порт канала (`channel_ports`), пространство адресов в
  туннеле (`lan_space`); соседи после действий — `channel_touch`, `smb_sync`;
- `sshd` — место своего порта: берётся при каждой сборке таблицы;
- `names` — порт сети: разрешение имён списка входа (`_net.Dns()`; тестам — по протоколу `_net.Names`:
  `resolve(name) -> list[str]`, DNS не ответил — `OSError`). Память ответов (`spec/resolve.TTL`, 15 мин) и
  «DNS молчит — прежний ответ» — у модуля;
- `monotonic` — монотонные часы памяти ответов (тестам — свои).

Модуль объявляет ядру: такт `firewall.sync` (период `monitor`, первый — на старте: базу могли сменить без агента, образ —
потерять; будится коммитами и правкой настроек `devices`, `users`, `peers`, `resolver`, `slots`): сверка таблицы и «вход открыт всем» раз на состав имён;
замечания (`remarks.RANKS`); логическое имя `firewall.open_told`; реакции на правку своих ключей руками
(`setting_reacts`: сверка таблицы). Ключи состояния — `st_firewall` (`ssh_open_unresolved_seen`). Шагов старта нет.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Final

from awgbot.agent.devices import api as devices_api
from awgbot.agent.firewall import open as fw_open
from awgbot.agent.firewall import remarks as fw_remarks
from awgbot.agent.firewall._core import Core
from awgbot.agent.firewall._host import Host
from awgbot.agent.firewall._net import Names
from awgbot.agent.firewall.api import Api
from awgbot.agent.firewall.needs import Sshd
from awgbot.agent.firewall.events import ONCE
from awgbot.agent.firewall.model import SETTINGS
from awgbot.agent.firewall.ops import Firewall
from awgbot.agent.firewall.spec.facts import Gather
from awgbot.agent.firewall.spec.resolve import Remembered
from awgbot.agent.firewall.store import MODULE, Store
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import Job, Period
from awgbot.agent.kernel.wiring import Base, Bind, Built, Remark
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.slots import api as slots_api
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.firewall")

NAME: Final = MODULE
SYNC_JOB: Final = "firewall.sync"


def build(base: Base, *, host: Host, devices: devices_api.Api, peers: peers_api.Ifaces, resolver: resolver_api.Api,
          slots: slots_api.Api, sshd: Bind[Sshd], names: Names,
          monotonic: Callable[[], float] = time.monotonic) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    core = Core(conf=base.conf, host=host, store=store, events=base.events,
                gather=Gather(host=host, devices=devices, peers=peers, resolver=resolver, slots=slots),
                names=Remembered(names, monotonic=monotonic),
                sshd=sshd, slots=slots)
    ops = Firewall(core)

    def sync_tick() -> Moment | None:
        try:
            spec = core.spec()
            core.host.put(spec.host)
        except (HostRefused, ApiError) as e:
            log.warning("файервол: таблица не сверена: %s", e)
            return None
        fw_open.told(core, spec.allowed)
        return None

    def react() -> None:
        try:
            ops.sync()
        except (HostRefused, ApiError) as e:
            log.warning("файервол: таблица после правки настроек не поставлена (доставит сверка): %s", e)

    def remarks() -> tuple[Remark, ...]:
        return fw_remarks.remarks(core)

    return Built[Api](NAME, Api, ops,
                      jobs=(Job(SYNC_JOB, Period("monitor"), sync_tick,
                                wake=("devices", "users", "peers", "resolver", "slots"), at_start=True),),
                      remarks=remarks, once=ONCE, setting_reacts={d.key: react for d in SETTINGS})


__all__ = ["NAME", "SYNC_JOB", "build"]
