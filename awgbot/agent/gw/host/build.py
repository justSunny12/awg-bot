"""build.py — сборка модуля gw.host (только роль шлюза).

    gw_host, gw_peers = gw_host_build.build(base, host=gw_host_core.Core(host), net=<сеть наружу: Names>,
                                             identity=identity.api)

Ответ — кортеж из двух `Built`: свой (`gw.host`, договор `api.Api`) и общий договор сервера `peers`
(договор `peers.api.Service`, исполнитель — `serves.Service`); `roles.GATEWAY_ORDER` называет `peers` сразу за
`gw.host`. Портов модуль не объявляет и не исполняет; привязок у сборки нет.

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — тот же `Core` над подставным
  клиентом); сборка раздаёт его частям под протоколами `_host.Rig`, `_host.Routes`, `_host.Ifaces` — каждой
  только те стороны, что она зовёт; у `Core` есть `monotonic` — часы срока ожидания задания полной обвязки
  `link.gw_join_finish`);
- `net` — сеть наружу по протоколу `follow.Names`: `resolve4(host, timeout)` — первый IPv4 имени через системный
  резолвер (пусто — не разрешилось за `timeout`, потолок `follow.RESOLVE_S` = 3 с); у сборки умолчания нет, в
  роли — `common.dnsauth.Names()` (системный резолвер, сеть — швом `dnsauth.Net`);
- `monotonic` — монотонные часы сроков ожидания внутри операций (проба рукопожатия линка `LINK_PROBE_S` и
  аплинка `UPLINK_PROBE_S`, юнит обвязки запускается — прогон идёт или запуск ждёт очереди systemd — до 120 с
  перед транзакцией env + link, до `REASSERT_WAIT_S` от начала его перезапуска в транзакции и в её откате и ещё
  до `UNIT_WAIT_S` в транзакции,
  повтор строк юнита в откате при занятой обвязке — до 120 с) и окна перевыставления `REASSERT_GAP_S`; тестам —
  `FakeClock.monotonic`;
- `sleep` — пауза между опросами в этих ожиданиях (рукопожатие — раз в 3 с, юнит и повтор строк юнита в откате —
  раз в 5 с, повтор итога транзакции аплинка — 2 с, до трёх раз); тестам — своя, двигающая подставные часы.

Время моментов (метки, факты такта, прикол адреса аплинка по часам стены, возраст рукопожатий) — часы ядра
`base.clock`; месяц счёта линка — календарный в поясе показа `base.conf.tz()`. Настройки — `model.HANDSHAKE_MAX_AGE`
(порог «линк жив» в фактах линка) и `model.UPLINK_INTERFACE` (интерфейс аплинка, заданный явно; обе читаются на
каждом обращении); проверка владельца ключа `app.gateway.uplink_interface` (`Built.setting_checks`) — форма имени
интерфейса (`probe.reads.uplink_named`: пусто или `IfName`, иначе `invalid{why: uplink_interface}`).

Модуль объявляет ядру такт `gw.host.follow` — перерезолв аплинка и линка: `Every(60)`, сдвиг до 24 с, сетевой
(`network=True`), действует над хостом (`acts="host"`); первый запуск — через период со сдвигом (у такта нет
отдельной задержки первого запуска). Обход, запись фактов и лечение — шаги такта монитора (`gw.mon` зовёт
`probe`, `observed`, `heal`), своего расписания не имеют. Замечания при запуске о линке и обвязке — `remarks.py`
(места строк — `remarks.RANKS`); шлюз ещё не подключён (администратора нет — его назначает подключение) — их нет. Событий, шагов старта и долгих задач нет.

Состояние процесса (не переживает перезапуск): замок применения, момент последнего перевыставления (до первого —
окно открыто), последний прочитанный автозапуск юнита обвязки, «уже сказано» о `Endpoint`-адресе аплинка и о
кэше резолвера против прикола, прежний конфиг линка на время транзакции env + link, журнал зафиксированной
транзакции аплинка, который не убрался из базы.
"""
from __future__ import annotations

import time
from typing import Callable

from awgbot.agent.gw.host._host.core import Core
from awgbot.agent.gw.host.api import Api
from awgbot.agent.gw.host.facts import Facts
from awgbot.agent.gw.host.follow import Follower, Names
from awgbot.agent.gw.host.issued import Issued
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.model import UPLINK_INTERFACE
from awgbot.agent.gw.host.month import Month
from awgbot.agent.gw.host.ops import GwHost
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.gw.host.remarks import remarks
from awgbot.agent.gw.host.serves import Service
from awgbot.agent.gw.host.store import Store
from awgbot.agent.gw.host.txn.envlink import EnvLink
from awgbot.agent.gw.host.txn.switch import Switch
from awgbot.agent.gw.host.txn.uplink import UplinkTxn
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.sched import Every, Job
from awgbot.agent.kernel.wiring import Base, Built, Remark
from awgbot.agent.peers import api as peers_api

NAME = "gw.host"
PEERS = "peers"
FOLLOW_JOB = "gw.host.follow"
FOLLOW_EVERY_S = 60
FOLLOW_JITTER_S = 24


def build(base: Base, *, host: Core, net: Names, identity: identity_api.Api, monotonic: Callable[[], float] = time.monotonic,
          sleep: Callable[[float], None] = time.sleep) -> tuple[Built[Api], Built[peers_api.Service]]:
    store = Store(base.kernel, strict=base.strict, clock=base.clock)
    month = Month(store=store, clock=base.clock, conf=base.conf)
    facts = Facts(store=store, month=month, clock=base.clock)
    rs = Reasserter(rig=host, store=store, monotonic=monotonic, sleep=sleep)
    prober = Prober(rig=host, routes=host, ifaces=host, store=store, month=month, conf=base.conf, clock=base.clock,
                    reasserter=rs, monotonic=monotonic)
    envlink = EnvLink(rig=host, routes=host, ifaces=host, reasserter=rs, prober=prober, facts=facts, store=store,
                      clock=base.clock, monotonic=monotonic, sleep=sleep)
    follower = Follower(rig=host, ifaces=host, lock=rs.lock, names=net, clock=base.clock, prober=prober,
                        monotonic=monotonic)
    ops = GwHost(rig=host, ifaces=host, clock=base.clock, facts=facts, prober=prober, reasserter=rs, envlink=envlink,
                 uplink=UplinkTxn(rig=host, ifaces=host, store=store, reasserter=rs, prober=prober, facts=facts,
                                  clock=base.clock, monotonic=monotonic, sleep=sleep),
                 switch=Switch(rig=host, reasserter=rs, prober=prober, envlink=envlink, facts=facts), follower=follower,
                 issued=Issued(rig=host, store=store, clock=base.clock),
                 month=month)

    def follow() -> None:
        follower.tick()

    def said() -> tuple[Remark, ...]:
        # до первого подключения обвязки и не должно быть, а замечание дождалось бы его и пришло администратору
        return () if identity.admin() is None else remarks(host, host)

    own = Built[Api](NAME, Api, ops, jobs=(Job(FOLLOW_JOB, Every(FOLLOW_EVERY_S), follow, network=True,
                                               jitter=FOLLOW_JITTER_S, acts="host"),),
                     remarks=said, setting_checks={UPLINK_INTERFACE.key: reads.uplink_named})
    service = Built[peers_api.Service](PEERS, peers_api.Service,
                                       Service(ifaces=host, facts=facts, prober=prober, clock=base.clock))
    return own, service


__all__ = ["FOLLOW_EVERY_S", "FOLLOW_JITTER_S", "FOLLOW_JOB", "NAME", "PEERS", "build"]
