"""build.py — сборка модуля firewall (сервер; на шлюзе половину `Inbound` исполняет сторона `gw.sshaccess`,
гостевой экземпляр модуль не собирает: у зоны своя таблица службы хоста зоны).

    firewall_sections: Bind[firewall_api.Sections] = Bind("firewall.sections")
    firewall_sshd: Bind[firewall_api.Sshd] = Bind("firewall.sshd")
    firewall = firewall_build.build(base, host=firewall_core.Core(host), devices=devices.api, peers=peers.api,
                                    resolver=resolver.api, slots=slots.api, sections=firewall_sections,
                                    sshd=firewall_sshd, names=firewall_names.Dns())
    …
    routing_nat.put(firewall_serves.Nat(firewall.api))                  # порт `routing.Nat`
    slots_filter.put(firewall_serves.Filter(firewall.api))               # порт `slots.Filter`
    firewall_sshd.put(sshaccess_serves.Sshd(sshaccess.api))              # порт `firewall.Sshd`
    firewall_sections.put(reserve_serves.Sections(reserve.api))          # роль без пары — firewall_serves.NoSections()

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `fw.host_*`, `route.default_devs`,
  `host.fw_rivals`; тестам — по протоколу `_host.Host`);
- `devices` — адреса устройств администратора (`admin_addresses`);
- `peers` — интерфейсы и подсети пользователей (`ifaces`), открытое конфигов каталога AWG (`heads`: порты);
- `resolver` — резолвер администратора (`admin`: адрес, поставлен ли; не узнать — адрес принятой таблицы);
- `slots` — линки слотов и заявок (`fw_links`), порт канала (`channel_ports`), пространство адресов в
  туннеле (`lan_space`); соседи после действий — `channel_touch`, `smb_sync`;
- `sections`, `sshd` — места своих портов: берутся при каждой сборке таблицы;
- `names` — порт сети: разрешение имён списка входа (`_names.Dns()`; тестам — по протоколу `_names.Names`:
  `resolve(name) -> list[str]`, DNS не ответил — `OSError`). Память ответов (`spec/resolve.TTL`, 15 мин) и
  «DNS молчит — прежний ответ» — у модуля;
- `monotonic` — монотонные часы памяти ответов (тестам — свои).

Модуль объявляет ядру: такт `firewall.sync` (период `monitor`; будится коммитами и правкой настроек
`devices`, `users`, `peers`, `resolver`, `slots`): сверка таблицы и «вход открыт всем» раз на состав имён;
такт `firewall.trial` (`Every(10)` со сдвигом до 5 с; без записи пробы службу хоста не спрашивает; ответ —
срок идущей пробы + 2 с; начало пробы само просит такт к сроку — `Timer.after`); замечания
(`remarks.RANKS`); логическое имя `firewall.open_told`; реакции на правку своих ключей руками
(`setting_reacts`: сверка таблицы). Ключи состояния — `st_firewall` (`fw_trial`, `fw_trial_last`,
`ssh_open_unresolved_seen`). Шагов старта нет.

Отказ `failed{why: not_accepted}` подтверждения несёт поля отказа службы хоста `op`, `code`, `host_why`
(причина службы хоста — под своим именем: `why` занят причиной отказа модуля), `detail`. Раздел резерва не
узнан (`FactsUnknown`) — отказ `unavailable{via: core, …}`: службы хоста, что не ответила резерву, если
резерв её назвал (`__cause__`), иначе с пустой операцией.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Final

from awgbot.agent.devices import api as devices_api
from awgbot.agent.firewall import open as fw_open
from awgbot.agent.firewall import put as fw_put
from awgbot.agent.firewall import remarks as fw_remarks
from awgbot.agent.firewall._core import Core
from awgbot.agent.firewall._host import Host
from awgbot.agent.firewall._names import Names
from awgbot.agent.firewall.api import Api, FactsUnknown, Sections, Sshd
from awgbot.agent.firewall.events import ONCE
from awgbot.agent.firewall.model import SETTINGS
from awgbot.agent.firewall.ops import TRIAL_JOB, Firewall
from awgbot.agent.firewall.spec.facts import Gather
from awgbot.agent.firewall.spec.resolve import Remembered
from awgbot.agent.firewall.store import MODULE, Store
from awgbot.agent.firewall.trial import tick as trial_tick
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import Every, Job, Period
from awgbot.agent.kernel.wiring import Base, Bind, Built, Remark
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.slots import api as slots_api
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.firewall")

NAME: Final = MODULE
SYNC_JOB: Final = "firewall.sync"
TRIAL_EVERY_S: Final = 10
TRIAL_JITTER_S: Final = 5


def build(base: Base, *, host: Host, devices: devices_api.Api, peers: peers_api.Ifaces, resolver: resolver_api.Api,
          slots: slots_api.Api, sections: Bind[Sections], sshd: Bind[Sshd], names: Names,
          monotonic: Callable[[], float] = time.monotonic) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    core = Core(conf=base.conf, host=host, store=store, events=base.events, clock=base.clock, actor=base.actor,
                gather=Gather(host=host, devices=devices, peers=peers, resolver=resolver, slots=slots),
                names=Remembered(names, monotonic=monotonic),
                sections=sections, sshd=sshd, slots=slots)
    ops = Firewall(core, timer=base.timer)

    def sync_tick() -> Moment | None:
        try:
            spec = core.spec()
            fw_put.put(core, spec.host)
        except (HostRefused, FactsUnknown, ApiError) as e:
            log.warning("файервол: таблица не сверена: %s", e)
            return None
        fw_open.told(core, spec.allowed)
        return None

    def trial() -> Moment | None:
        return trial_tick.tick(core)

    def react() -> None:
        try:
            ops.sync()
        except (HostRefused, ApiError) as e:
            log.warning("файервол: таблица после правки настроек не поставлена (доставит сверка): %s", e)

    def remarks() -> tuple[Remark, ...]:
        return fw_remarks.remarks(core)

    return Built[Api](NAME, Api, ops,
                      jobs=(Job(SYNC_JOB, Period("monitor"), sync_tick,
                                wake=("devices", "users", "peers", "resolver", "slots")),
                            Job(TRIAL_JOB, Every(TRIAL_EVERY_S), trial, jitter=TRIAL_JITTER_S)),
                      remarks=remarks, once=ONCE, setting_reacts={d.key: react for d in SETTINGS})


__all__ = ["NAME", "SYNC_JOB", "build"]
