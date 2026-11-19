"""build.py — сборка модуля gw.host (только роль шлюза).

    gw_host, gw_peers = gw_host_build.build(base, host=gw_host_core.Core(host), net=<сеть наружу: Names>)

Ответ — кортеж из двух `Built`: свой (`gw.host`, договор `api.Api`) и общий договор сервера `peers`
(договор `peers.api.Service`, исполнитель — `serves.Service`); `roles.GATEWAY_ORDER` называет `peers` сразу за
`gw.host`. Портов модуль не объявляет и не исполняет; привязок у сборки нет.

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу `_host.Host`;
  у `Core` есть `monotonic` — часы срока ожидания задания полной обвязки `link.gw_join_finish`);
- `net` — сеть наружу по протоколу `follow.Names`: `resolve4(host, timeout)` — первый IPv4 имени через системный
  резолвер (пусто — не разрешилось за `timeout`, потолок `follow.RESOLVE_S` = 3 с), `authoritative(name)` —
  адреса записи A и TTL у авторитетного сервера зоны (`None` — не прочиталась); у сборки умолчания нет, в роли —
  `common.dnsauth.Names()` (системный резолвер и поход к авторитетному серверу, сеть — швом `dnsauth.Net`);
- `monotonic` — монотонные часы сроков ожидания внутри операций (проба рукопожатия линка `LINK_PROBE_S` и
  аплинка `UPLINK_PROBE_S`, юнит обвязки в `activating` — до 120 с перед транзакцией env + link и до
  `UNIT_WAIT_S` после перевыставления) и окна перевыставления `REASSERT_GAP_S`; тестам — `FakeClock.monotonic`;
- `sleep` — пауза между опросами в этих ожиданиях (рукопожатие — раз в 3 с, юнит — раз в 5 с, повтор итога
  транзакции аплинка — 2 с, до трёх раз); тестам — своя, двигающая подставные часы;
- `hostname` — имя машины в токене пометки (`claim`).

Время моментов (метки, факты такта, прикол адреса аплинка по часам стены, возраст рукопожатий) — часы ядра
`base.clock`. Настройка — `model.HANDSHAKE_MAX_AGE` (порог «линк жив» в фактах линка).

Модуль объявляет ядру такт `gw.host.follow` — перерезолв аплинка: `Every(60)`, сдвиг до 24 с, сетевой
(`network=True`), действует над хостом (`acts="host"`); первый запуск — через период со сдвигом (у такта нет
отдельной задержки первого запуска). Обход, запись фактов и лечение — шаги такта монитора (`gw.mon` зовёт
`probe`, `observed`, `heal`), своего расписания не имеют. Событий нет; шагов старта, долгих задач, замечаний
нет.

Состояние процесса (не переживает перезапуск): замок применения, момент последнего перевыставления (до первого —
окно открыто), последний прочитанный автозапуск юнита обвязки, «уже сказано» о `Endpoint`-адресе аплинка и о
кэше резолвера против прикола.
"""
from __future__ import annotations

import socket
import time
from typing import Callable

from awgbot.agent.gw.host._host import Host
from awgbot.agent.gw.host.api import Api
from awgbot.agent.gw.host.facts import Facts
from awgbot.agent.gw.host.follow import Follower, Names
from awgbot.agent.gw.host.issued import Issued
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.month import Month
from awgbot.agent.gw.host.ops import GwHost
from awgbot.agent.gw.host.probe import Prober
from awgbot.agent.gw.host.serves import Service
from awgbot.agent.gw.host.store import Store
from awgbot.agent.gw.host.txn.envlink import EnvLink
from awgbot.agent.gw.host.txn.switch import Switch
from awgbot.agent.gw.host.txn.uplink import UplinkTxn
from awgbot.agent.kernel.sched import Every, Job
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.peers import api as peers_api

NAME = "gw.host"
PEERS = "peers"
FOLLOW_JOB = "gw.host.follow"
FOLLOW_EVERY_S = 60
FOLLOW_JITTER_S = 24


def build(base: Base, *, host: Host, net: Names, monotonic: Callable[[], float] = time.monotonic,
          sleep: Callable[[float], None] = time.sleep,
          hostname: Callable[[], str] = socket.gethostname) -> tuple[Built[Api], Built[peers_api.Service]]:
    store = Store(base.kernel, strict=base.strict, clock=base.clock)
    month = Month(store=store, clock=base.clock)
    facts = Facts(store=store, month=month, clock=base.clock)
    rs = Reasserter(host=host, monotonic=monotonic, sleep=sleep)
    prober = Prober(host=host, store=store, month=month, conf=base.conf, clock=base.clock, reasserter=rs,
                    monotonic=monotonic)
    envlink = EnvLink(host=host, store=store, reasserter=rs, prober=prober, clock=base.clock, monotonic=monotonic,
                      sleep=sleep)
    follower = Follower(host=host, store=store, names=net, clock=base.clock, prober=prober)
    ops = GwHost(host=host, clock=base.clock, facts=facts, prober=prober, reasserter=rs, envlink=envlink,
                 uplink=UplinkTxn(host=host, store=store, reasserter=rs, prober=prober, clock=base.clock,
                                  monotonic=monotonic, sleep=sleep),
                 switch=Switch(host=host, reasserter=rs, prober=prober, envlink=envlink), follower=follower,
                 issued=Issued(host=host, store=store, clock=base.clock, prober=prober, hostname=hostname),
                 month=month)

    def follow() -> None:
        follower.tick()

    own = Built[Api](NAME, Api, ops, jobs=(Job(FOLLOW_JOB, Every(FOLLOW_EVERY_S), follow, network=True,
                                               jitter=FOLLOW_JITTER_S, acts="host"),))
    service = Built[peers_api.Service](PEERS, peers_api.Service,
                                       Service(host=host, facts=facts, prober=prober, clock=base.clock))
    return own, service


__all__ = ["FOLLOW_EVERY_S", "FOLLOW_JITTER_S", "FOLLOW_JOB", "NAME", "PEERS", "build"]
