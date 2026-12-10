"""build.py — сборка модуля peers (сервер; на шлюзе договор `Service` исполняет
`gw.host`).

    peers_window: Bind[peers_needs.Window] = Bind("peers.window")
    peers = peers_build.build(base, host=peers_core.Core(host), devices=devices.api, window=peers_window)
    …
    peering.put(peers_serves.Peering(peers.api))                  # порт `devices.Peering`
    peers_window.put(migration_serves.Window(migration.api))

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу
  `_host.Host`; у `Core` есть `monotonic` — часы срока ожидания задания заведения интерфейса);
- `devices` — договор `devices` (`wire`, `secret`, `quarantine`, `iface_promoted` — в транзакции финала);
- `window` — место своего порта (берётся в замере, не при сборке).

Модуль объявляет ядру:
- долгую задачу `peers.watch` (`Task`: длинное чтение `iface.conf_wait` по `watch.WATCH_S` подряд по
  каждому интерфейсу сервера, интерфейсы — разом, поток на интерфейс; `stop` проверяется перед каждым
  чтением) — ручная правка конфига и строки, которых приём модели из файла не взял (событие на приём);
- такт `peers.alive` (период `monitor`): замер живости, скачок, простой;
- шаг старта `peers.sweep`: строка `main` прежнего процесса — снять, если настройки её догнали, иначе
  дописать настройки (`window.Window.settle`), сверка
  (вернула пиры — `restored`), отметка живости без скачка;
- замечания при запуске `autostart_off`, `silent`, `conf_unreadable` (места — `remarks.*_RANK`);
- логическое имя «один раз на простой» `peers.down_told`;
- шаги слияния восстанавливаемой копии (`_merge.py`): строки `main` на другой линии прочь (фаза
  `main`; основной копии по её строке запоминается для фазы `last`), конфиги основного интерфейса и окна переезда (фаза `last` — по таблице устройств, какой её
  оставили шаги всех модулей).

Память параметров интерфейсов — на `lanes.MEMO_S` по часам ядра (`base.clock`).
"""
from __future__ import annotations

import threading

from awgbot.agent.devices import api as devices_api
from awgbot.agent.kernel.sched import Job, Period, Task
from awgbot.agent.kernel.wiring import Base, Bind, Built, Remark, Start
from awgbot.agent.peers import _merge, remarks as peers_remarks
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.alive import Liveness
from awgbot.agent.peers.api import Api
from awgbot.agent.peers.needs import Window
from awgbot.agent.peers.events import ONCE
from awgbot.agent.peers.facts import Facts
from awgbot.agent.peers.lanes import Lanes
from awgbot.agent.peers.ops import Peers
from awgbot.agent.peers.store import Store
from awgbot.agent.peers.sweep import Sweeper
from awgbot.agent.peers.watch import Watcher
from awgbot.agent.peers.window import Window as WindowOps

NAME = "peers"
WATCH_TASK = "peers.watch"
ALIVE_JOB = "peers.alive"


def build(base: Base, *, host: Host, devices: devices_api.Api, window: Bind[Window]) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    lanes = Lanes(store=store, host=host, conf=base.conf, clock=base.clock)
    liveness = Liveness(store=store, lanes=lanes, host=host, conf=base.conf, clock=base.clock, events=base.events,
                        window=window)
    sweeper = Sweeper(store=store, lanes=lanes, host=host, devices=devices, events=base.events)
    frame = WindowOps(store=store, lanes=lanes, host=host, conf=base.conf, clock=base.clock, devices=devices)
    merging = _merge.Steps(devices=devices, settings=base.conf, store=store)
    ops = Peers(liveness=liveness, lanes=lanes, facts=Facts(lanes=lanes, host=host, clock=base.clock), window=frame,
                sweeper=sweeper)
    watcher = Watcher(lanes=lanes, host=host, sweeper=sweeper, store=store, events=base.events)

    def start_sweep() -> None:
        frame.settle()
        try:
            sweeper.sweep()
        finally:
            liveness.mark()

    def remarks() -> tuple[Remark, ...]:
        return peers_remarks.remarks(lanes=lanes, host=host, liveness=liveness)

    def watch(stop: threading.Event) -> None:
        watcher.run(stop)

    return Built[Api](NAME, Api, ops,
                      jobs=(Job(ALIVE_JOB, Period("monitor"), liveness.tick),),
                      tasks=(Task(WATCH_TASK, watch, wake=watcher.poke),),
                      starts=(Start("peers.sweep", start_sweep),),
                      remarks=remarks, once=ONCE, merge={"main": merging.main, "last": merging.last})


__all__ = ["ALIVE_JOB", "NAME", "WATCH_TASK", "build"]
