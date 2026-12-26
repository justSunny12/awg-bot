"""build.py — сборка модуля gw.lan: VPN-транзит шлюза (состояние, списки-фиды, рецепт роутера).

    lan = gwlan_build.build(base, host=gwlan_core.Core(host), gwhost=gw_host.api, channel=gw_channel.api)
    parts — (…, gwlan_serves.Part(lan.api), …)              # порт `gw.channel.Part`, в порядке слоёв

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `lan.lists_refresh` с ожиданием задания до
  `core.lan.model.LISTS_S`, `lan.lists_state`, `lan.feed_put` (содержимое — временным файлом, дескриптором),
  `fw.gw_lan_table`, `iface.addrs_all`, `dns.upstreams`, `lan.resolver_bind`; у `Core` есть
  `monotonic` — часы срока ожидания задания; тестам — по протоколу `_host.Host`);
- `monotonic` — часы, против которых такт узнаёт шаг часов хоста (возраст молчания роутера);
- `gwhost` — договор `gw.host`: `env()` (режим VPN-транзита, подсети, резолвер), `plumbing()` (адрес шлюза в
  локальной сети — рецепт роутера), `reassert("repair", throttled=True)` — интерфейс переехал или таблицы
  `awg_lan` нет. Интерфейс локальной сети, причину неприменённого раздела и адрес шлюза такт `observe(probe)` берёт
  из `probe.plumbing` — обхода `gw.host` того же такта (`Plumbing.lan_if`, `lan_fail`, `lan_addr`; при отказе
  `lan_port53` — имя и адрес чужого слушателя порта 53, `lan_holder`, `lan_holder_addr`);
- `channel` — договор `gw.channel`: `state().online` (фиды возит канал — своя задача молчит), `send("lists_ack",
  …)` — ответ на доставку фидов.

Модуль объявляет ядру: такт `gw.lan.lists` (`Every(LISTS_EVERY_S)`, ходит в сеть — `network=True`, сдвиг 40 %
периода); первый запуск — через 2–5 мин после старта: шаг старта `gw.lan.first` просит его у планировщика
(`Timer.after(…, FIRST_S, jitter=FIRST_JITTER_S)`). Скачивает фиды помощник службы хоста, у агента своей сети
наружу нет. Ключи состояния — `st_gw_lan` (`seen`, `counters`, `lists_fails`, `feeds`). Порт `gw.channel.Part`
исполняет `serves.Part` — строится только над `Api` этой сборки. Память процесса — вердикт апстрима прошлого такта
и сборка фидов из частей.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Final

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.lan import lists
from awgbot.agent.gw.lan._host import Host
from awgbot.agent.gw.lan.api import Api
from awgbot.agent.gw.lan.ctx import Ctx
from awgbot.agent.gw.lan.model import LISTS_EVERY_S
from awgbot.agent.gw.lan.ops import Lan
from awgbot.agent.gw.lan.store import MODULE, Store
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import Every, Job
from awgbot.agent.kernel.wiring import Base, Built, Start
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.lan")

NAME: Final = MODULE
LISTS_JOB: Final = "gw.lan.lists"
FIRST_START: Final = "gw.lan.first"
LISTS_JITTER_S: Final = LISTS_EVERY_S * 4 // 10
FIRST_S: Final = 120                             # первый поход за списками — не раньше, чем через 2 мин
FIRST_JITTER_S: Final = 180                      #   и не позже 5 мин


def build(base: Base, *, host: Host, gwhost: gwhost_api.Api, channel: channel_api.Api,
          monotonic: Callable[[], float] = time.monotonic) -> Built[Api]:
    ctx = Ctx(host=host, gwhost=gwhost, channel=channel, store=Store(base.kernel, clock=base.clock,
                                                                      strict=base.strict),
              events=base.events, clock=base.clock, monotonic=monotonic)

    def tick() -> Moment | None:
        try:
            lists.tick(ctx)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: такт списков: %s", e)
        return None

    def first() -> None:
        base.timer.after(LISTS_JOB, FIRST_S, jitter=FIRST_JITTER_S)

    return Built[Api](NAME, Api, Lan(ctx),
                      jobs=(Job(LISTS_JOB, Every(LISTS_EVERY_S), tick, network=True, jitter=LISTS_JITTER_S),),
                      starts=(Start(FIRST_START, first),))


__all__ = ["FIRST_JITTER_S", "FIRST_S", "FIRST_START", "LISTS_JITTER_S", "LISTS_JOB", "NAME", "build"]
