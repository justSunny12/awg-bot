"""build.py — сборка модуля updates (сервер, шлюз, гостевой экземпляр).

Сервер:
    upd_hold: Bind[updates_api.Hold] = Bind("updates.hold")
    restarts: Bind[updates_api.Restarts] = Bind("updates.restarts")
    updates = updates_build.build(base, host=updates_host.Core(host, data_dir=paths.data), net=updates_net.GitHub(),
                                  hold=upd_hold, restarts=restarts, slots=slots.api, routing=routing.api,
                                  migration=migration.api, telegram=telegram.api, health=health.api)
    …
    upd_hold.put(reserve_serves.UpdatesHold(reserve.api)); restarts.put(reserve_serves.UpdatesRestarts(reserve.api))
    # сервер без пары — updates_serves.NoHold(), updates_serves.NoRestarts()
    # исполнения портов нижних: slots.Releases — updates_serves.Releases(updates.api);
    #   slots.Rider семейства `upd` — updates_serves.Rider(updates.api)
Шлюз — те же `host`, `net`, `hold`/`restarts` (`NoHold`, `NoRestarts`) и `telegram`; слотов, маршрутизации и переезда
нет (`None`): набора у шлюза нет, ступень по команде сервера ведёт `gw.upd` операциями модуля. Гостевой экземпляр —
только чтения (`SERVED["guest"]`): тактов и шагов старта у него нет.

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core(host, data_dir)` над клиентом службы хоста; `data_dir` — каталог данных
  агента с метками установщика, не назван — меток нет; тестам — по протоколу `_host.Host`);
- `net` — сеть наружу (`_net.GitHub()` над `common.net4.urlopen`; не назван — он же; тестам — по протоколу
  `_net.Net` либо подмена `net4.urlopen`);
- `hold`, `restarts` — места своих портов (берутся при вызове: в начале действия, перед установкой);
- `slots` — `list`, `channel`, `rekey_state`, `joins`, `say`; `routing` — `active`; `migration` — `state`, `generation`
  (потолок поколения цели при идущем переезде); `telegram` — `adapter` (шаг старта `updates.alive_self`);
- `health` — принимается по форме сборки роли и не зовётся: поколение поставки модуль читает манифестом;
- `lock` — манифест поставки (`install/awg.lock` рядом с кодом); `None` — у сборки манифеста нет.

Из `base`: роль, ядро (состояние `st_updates`), часы, настройки `model.SETTINGS`, выпуск событий `events.EMITS`,
просьбы планировщику (`updates.fleet` — `Timer.wake`).

Модуль объявляет ядру: такты `updates.check`, `updates.check_start`, `updates.prev_sweep` (сервер и шлюз),
`updates.fleet` (сервер) — `jobs.py`; шаги старта `updates.on_start` (до подъёма сокета: digest установки, итог
своего обновления, метка обрыва установки, разбор отката сторожем) и `updates.alive_self` (после подъёма сокета,
только сервер); действия «после доставки» `updates.rolled_told`, `updates.result_shown`; «один раз»
`updates.notified`; проверку владельца ключа `updates.poll_schedule` («never» в файле читается как «month»).
Исполнения портов нижних (`serves.Releases`, `serves.Rider`) строятся над `Built.api` этой сборки.
"""
from __future__ import annotations

from pathlib import Path

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start
from awgbot.agent.migration import api as migration_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.settings.model import FORMAT
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import _supply
from awgbot.agent.updates import events as updates_events
from awgbot.agent.updates._ctx import Ctx, Memory
from awgbot.agent.updates._host import Host
from awgbot.agent.updates._net import GitHub, Net
from awgbot.agent.updates.api import Api, Hold, Restarts
from awgbot.agent.updates.jobs import jobs
from awgbot.agent.updates.model import POLL_SCHEDULE
from awgbot.agent.updates.ops import Updates
from awgbot.agent.updates.store import MODULE, Store
from awgbot.proto.errors import ApiError

NAME = MODULE


def poll_schedule(word: str) -> str:
    """Проверка владельца ключа расписания: «never» прежних установок — «month» (расписания «никогда» нет:
    проверка идёт всегда ради строки «доступна»)."""
    got = str(word).strip().lower()
    if got == "never":
        return "month"
    if got in ("day", "week", "month"):
        return got
    raise ApiError("failed", {"why": FORMAT})


def build(base: Base, *, host: Host, hold: Bind[Hold], restarts: Bind[Restarts], net: Net | None = None,
          slots: slots_api.Api | None = None, routing: routing_api.Api | None = None,
          migration: migration_api.Api | None = None, telegram: telegram_api.Api | None = None,
          health: health_api.Api | None = None, lock: str | Path | None = _supply.LOCK_PATH) -> Built[Api]:
    ctx = Ctx(role=base.role, store=Store(base.kernel, strict=base.strict), clock=base.clock, conf=base.conf,
              events=base.events, timer=base.timer, host=host, net=net if net is not None else GitHub(), hold=hold,
              restarts=restarts, slots=slots, routing=routing, migration=migration, telegram=telegram,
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
