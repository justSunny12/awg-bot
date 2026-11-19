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
`updates.notified`; проверку владельца ключа `updates.poll_schedule` («never» в файле читается как «month» и тем же
действием выключает уведомления о выпусках — `poll_schedule_check`).
Исполнения портов нижних (`serves.Releases`, `serves.Rider`) строятся над `Built.api` этой сборки.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start
from awgbot.agent.migration import api as migration_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.settings.model import FORMAT
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import events as updates_events
from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx, Memory
from awgbot.agent.updates._host import Host
from awgbot.agent.updates._net import GitHub, Net
from awgbot.agent.updates.api import Api, Hold, Restarts
from awgbot.agent.updates.jobs import jobs
from awgbot.agent.updates.model import POLL_SCHEDULE
from awgbot.agent.updates.ops import Updates
from awgbot.agent.updates.store import MODULE, Store
from awgbot.common import version
from awgbot.proto.errors import ApiError

NAME = MODULE


def poll_schedule(word: str) -> str:
    """Слово расписания проверки → значение для файла: «never» прежних установок — «month» (расписания «никогда»
    нет: проверка идёт всегда ради строки «доступна»)."""
    got = str(word).strip().lower()
    if got == "never":
        return "month"
    if got in ("day", "week", "month"):
        return got
    raise ApiError("failed", {"why": FORMAT})


def poll_schedule_check(store: Store) -> Callable[[str], str]:
    """Проверка владельца ключа `updates.poll_schedule`. «never» тем же действием выключает уведомления о новых
    выпусках (как в выпуске 4.2.0: прежнее «никогда» — это «месяц» и тишина): кто писал «никогда», не хотел слышать
    о выпусках, а проверка теперь идёт всегда. Единственное действие проверки сверх слова — эта отметка: её зовут
    запись операцией и сверка файла, исправленного руками."""
    def check(word: str) -> str:
        got = poll_schedule(word)
        if str(word).strip().lower() == "never":
            store.put(st.MUTED, "1")
        return got
    return check


def build(base: Base, *, host: Host, hold: Bind[Hold], restarts: Bind[Restarts], net: Net | None = None,
          slots: slots_api.Api | None = None, routing: routing_api.Api | None = None,
          migration: migration_api.Api | None = None, telegram: telegram_api.Api | None = None,
          health: health_api.Api | None = None, lock: str | Path | None = version.AWG_LOCK) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    ctx = Ctx(role=base.role, store=store, clock=base.clock, conf=base.conf,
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
                      setting_checks={POLL_SCHEDULE.key: poll_schedule_check(store)})


__all__ = ["NAME", "build", "poll_schedule", "poll_schedule_check"]
