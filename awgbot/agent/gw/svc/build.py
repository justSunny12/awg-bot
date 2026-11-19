"""build.py — сборка модуля gw.svc: сервисы соседних сетей (SMB в туннеле).

    svc = gwsvc_build.build(base, host=gwsvc_core.Core(host), gwhost=gw_host.api, channel=gw_channel.api)
    parts — (…, gwsvc_serves.Part(svc.api), …)              # порт `gw.channel.Part`, в порядке слоёв

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `dns.mdns_ready`, `dns.mdns_browse("_smb._tcp")`,
  `lan.services_put(services, nets)` с ожиданием задания до `core.lan.model.DOMAIN_S` (`nets` — свои подсети
  `lan_subnets`: зоны обзора DNS-SD для устройств своей сети), `dns.query_local("_smb._tcp.<домен обзора>", "PTR",
  "IN")`, `unit.state("avahi-daemon.service")`;
  у `Core` есть `monotonic` — часы срока ожидания задания; тестам — по протоколу `_host.Host`);
- `gwhost` — договор `gw.host`: `env()` (свои подсети `lan_subnets` — функция работает, только когда они названы;
  подсети соседей `peer_lan_nets` — чистка записей соседей; `lan_mode`), `reassert("peer_services",
  throttled=True)` — помощника записей нет;
- `channel` — договор `gw.channel`: `state().online`, `send` (`svc`, `peer_svc_ack`), `retry_note("peer_svc", broken)`
  после каждого применения записей (поломка записи входного файла помощнику — её код; прочее и успех — пусто),
  `retry_due("peer_svc")` на такте; просьба прислать записи снова — свой список `svc` заново.

Модуль объявляет ядру такт `gw.svc.scan` (`Every(SCAN_EVERY_S)`, сдвиг 40 % периода: обзор не покидает сегмент сети,
но с тактом монитора совпадать не должен); первый — через 2–5 мин после старта: шаг старта `gw.svc.first` просит его у
планировщика (`Timer.after(…, FIRST_S, jitter=FIRST_JITTER_S)`). Ключи состояния — `st_gw_svc` (`local`, `peer`,
`error`, `pending`, `seen`). Память процесса — промахи обзора по серверу (гистерезис исчезновения). Порт
`gw.channel.Part` исполняет `serves.Part` — строится только над `Api` этой сборки. Проверка «резолвер отдаёт записи
соседей» — живой вопрос своему резолверу (`dns.query_local`): не ответил — «не проверено».
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.svc._host import Host
from awgbot.agent.gw.svc.api import Api
from awgbot.agent.gw.svc.ctx import Ctx
from awgbot.agent.gw.svc.model import SCAN_EVERY_S
from awgbot.agent.gw.svc.ops import Services
from awgbot.agent.gw.svc.store import MODULE, Store
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import Every, Job
from awgbot.agent.kernel.wiring import Base, Built, Start
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.svc")

NAME: Final = MODULE
SCAN_JOB: Final = "gw.svc.scan"
FIRST_START: Final = "gw.svc.first"
SCAN_JITTER_S: Final = SCAN_EVERY_S * 4 // 10
FIRST_S: Final = 120                             # первый обзор — не раньше, чем через 2 мин
FIRST_JITTER_S: Final = 180                      #   и не позже 5 мин


def build(base: Base, *, host: Host, gwhost: gwhost_api.Api, channel: channel_api.Api) -> Built[Api]:
    ctx = Ctx(host=host, gwhost=gwhost, channel=channel,
              store=Store(base.kernel, clock=base.clock, strict=base.strict), clock=base.clock)
    ops = Services(ctx)

    def tick() -> Moment | None:
        try:
            ops.scan()
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: обзор SMB: %s", e)
        return None

    def first() -> None:
        base.timer.after(SCAN_JOB, FIRST_S, jitter=FIRST_JITTER_S)

    return Built[Api](NAME, Api, ops, jobs=(Job(SCAN_JOB, Every(SCAN_EVERY_S), tick, jitter=SCAN_JITTER_S),),
                      starts=(Start(FIRST_START, first),))


__all__ = ["FIRST_JITTER_S", "FIRST_S", "FIRST_START", "NAME", "SCAN_JITTER_S", "SCAN_JOB", "build"]
