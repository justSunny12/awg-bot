"""build.py — сборка модуля updates (сервер и шлюз; как его собирают роли — `roles/server.py`, `roles/gateway.py`).

Сервер называет договоры `slots`, `routing`, `migration`; исполнения портов нижних: `slots.Releases` —
`serves.Releases`, `slots.Rider` семейства `upd` — `serves.Rider`. Шлюз — те же `host`, `net` и `telegram`;
слотов, маршрутизации и переезда нет — сборка шлюза передаёт `None` явно: набора у шлюза нет, ступень по команде
сервера ведёт `gw.upd` операциями модуля.

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core(host, data_dir)` над клиентом службы хоста; `data_dir` — каталог данных
  агента с метками установщика, не назван — меток нет; тестам — по протоколу `_host.Host`);
- `net` — сеть наружу (`_net.GitHub()` над `common.net4.urlopen`; обе роли называют его явно; не назван — он же;
  тестам — по протоколу `_net.Net` либо подмена `net4.urlopen`);
- `slots` — `list`, `get`, `channel`, `channel_alive`, `rekey_state`, `joins`, `say`; `routing` — `active`;
  `migration` — `state`, `generation` (потолок поколения цели при идущем переезде); `telegram` — `adapter` (шаг старта
  `updates.alive_self`); у договоров соседей умолчания нет: забытый в сборке сервера договор молча снял бы набор
  шлюзов, потолок поколения или отметку жизни — пусть это ловит проверка типов;
- `sweep` — порт `needs.SweepGate` (поздняя привязка `Bind`: канал шлюза собирается позже `updates`; исполнение —
  `gw/upd/serves.py::SweepGate`); у шлюза обязателен (нет — `AssemblyError`), у сервера не называется — уборка
  снимка по сроку всегда можно;
- `lock` — манифест поставки (`install/awg.lock` рядом с кодом); `None` — у сборки манифеста нет.

Из `base`: роль, ядро (состояние `st_updates`), часы, настройки `model.SETTINGS`, выпуск событий `events.EMITS`,
просьбы планировщику (`updates.fleet` — `Timer.wake`).

Модуль объявляет ядру: такты `updates.check`, `updates.check_start`, `updates.prev_sweep` (сервер и шлюз),
`updates.fleet` (сервер) — `jobs.py`; шаги старта `updates.on_start` (до подъёма сокета: digest установки, итог
своего обновления, метка обрыва установки, разбор отката сторожем) и `updates.alive_self` (после подъёма сокета,
только сервер); действие «после доставки» `updates.rolled_told`; «один раз» `updates.notified`; проверку владельца
ключа `updates.poll_schedule` (`poll_schedule`: слово не из перечня — `failed{why: format}`).
Исполнения портов нижних (`serves.Releases`, `serves.Rider`) строятся над `Built.api` этой сборки.
"""
from __future__ import annotations

from pathlib import Path
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.kernel.wiring import AssemblyError, Base, Bind, Built, Start
from awgbot.agent.migration import api as migration_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.settings.model import FORMAT
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import events as updates_events, needs
from awgbot.agent.updates._ctx import Ctx, Memory
from awgbot.agent.updates._host import Host
from awgbot.agent.updates._net import GitHub, Net
from awgbot.agent.updates.api import Api
from awgbot.agent.updates.jobs import jobs
from awgbot.agent.updates.model import POLL_SCHEDULE
from awgbot.agent.updates.ops import Updates
from awgbot.agent.updates.store import MODULE, Store
from awgbot.common import version
from awgbot.proto.errors import ApiError

NAME = MODULE


def poll_schedule(word: str) -> str:
    """Слово расписания проверки → значение для файла. Расписания «никогда» нет: проверка идёт всегда ради строки
    «доступна»."""
    got = str(word).strip().lower()
    if got in ("day", "week", "month"):
        return got
    raise ApiError("failed", {"why": FORMAT})


def build(base: Base, *, host: Host, net: Net | None = None,
          slots: slots_api.Api | None, routing: routing_api.Api | None,
          migration: migration_api.Api | None, telegram: telegram_api.Api,
          sweep: Bind[needs.SweepGate] | None = None,
          lock: str | Path | None = version.AWG_LOCK) -> Built[Api]:
    if base.role == "gateway" and sweep is None:
        raise AssemblyError("сборке шлюза нужен порт updates.sweep: без него снимок убирался бы при сервере ниже")
    store = Store(base.kernel, strict=base.strict)
    ctx = Ctx(role=base.role, store=store, clock=base.clock, conf=base.conf,
              events=base.events, timer=base.timer, host=host, net=net if net is not None else GitHub(),
              slots=slots, routing=routing, migration=migration, telegram=telegram, sweep=sweep,
              lock=Path(lock) if lock is not None else None, mem=Memory(started=base.clock.now()))
    ops = Updates(ctx)
    starts: tuple[Start, ...] = ()
    if base.role == "server":
        starts = (Start("updates.on_start", ops._on_start),
                  Start("updates.alive_self", ops._alive_self, after_listen=True))
    elif base.role == "gateway":
        starts = (Start("updates.on_start", ops._on_start),)
    return Built[Api](NAME, Api, ops,
                      jobs=jobs(base.conf, check=ops._check_tick, check_start=ops._check_start, fleet=ops._fleet_tick,
                                prev_sweep=ops._prev_sweep),
                      starts=starts, acks=updates_events.acks(ops._rolled_told), once=updates_events.ONCE,
                      setting_checks={POLL_SCHEDULE.key: poll_schedule})


__all__ = ["NAME", "build", "poll_schedule"]
