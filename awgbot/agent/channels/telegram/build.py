"""build.py — сборка модуля channels.telegram (как его собирают роли — `roles/server.py`, `roles/gateway.py`).

Исполнение порта нижнего: `notify.eventq.Dialog` — `serves.Dialog` (во всех ролях).

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу `_host.Host`);
- `ui` — место `Plug` порта, который исполняет бот (провод агента ставит заглушку по соединению
  бота и снимает её с соединением; без бота — `NoUi`);
- `ui_dir` — каталог ждущих частей интерфейса (`UI_WAIT` в каталоге данных агента: `/var/lib/awg-bot/ui-wait`);
  не назван — часть не ждёт бота: не подключён — `failed{why: no_part}`;
- `monotonic` — монотонные часы срока в `adapter_put`; `name_wait_s` — сам срок (умолчание
  `_adapter.NAME_WAIT_S`, 60 с), за который бот на новом токене называет себя: срок идёт от передачи
  токена службе хоста, `adapter_put` ждёт ответа бота `Ui.identity` — его спрашивает `adapter_up`,
  которую провод агента зовёт после привета бота (тестам — подставные часы, а `adapter_up` зовёт
  подставная служба хоста, когда «перезапускает» бота).

Шаг старта `channels.telegram.reconcile` (до открытия диспетчера: привета бота ещё нет) — сверка записи адаптера с
юнитом части бота: записано «включён», а юнит выключен — «выключен» (агент остановлен между ответом службы хоста и
записью). Такт `channels.telegram.ask` — только на сервере, периодом `monitor` (вместе с замером `health.measure`, сдвиг
— у ядра): вопрос боту «кто ты» при включённом адаптере, как такт монитора шлюза (`gw.mon`) на шлюзе, — бот замечает
смену связи с Telegram сам, агент узнаёт её только вопросом. Адаптер в сборке не нужен: его нет — разница только в
`adapter().on`.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Final

from awgbot.agent.channels.telegram._adapter import NAME_WAIT_S, Adapters
from awgbot.agent.channels.telegram._host import Host
from awgbot.agent.channels.telegram._ui import Parts
from awgbot.agent.channels.telegram.api import Api, Ui
from awgbot.agent.channels.telegram.ops import Telegram
from awgbot.agent.channels.telegram.store import Store
from awgbot.agent.kernel.sched import Job, Period
from awgbot.agent.kernel.wiring import Base, Built, Plug, Start
from awgbot.proto.types import Moment

NAME = "channels.telegram"
# имя каталога ждущих частей интерфейса в каталоге данных агента: путь собирает сборка роли из своего каталога
# данных — там же следы интерфейса восстановленной копии, которые сюда переносит `backups`
UI_WAIT: Final = "ui-wait"
ASK_JOB: Final = "channels.telegram.ask"
RECONCILE: Final = "channels.telegram.reconcile"
SERVER: Final = frozenset({"server"})          # на шлюзе вопрос задаёт такт монитора `gw.mon`


def build(base: Base, *, host: Host, ui: Plug[Ui], ui_dir: str | Path | None = None,
          monotonic: Callable[[], float] = time.monotonic, name_wait_s: float = NAME_WAIT_S) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    adapters = Adapters(store=store, host=host, ui=ui, monotonic=monotonic, wait_s=name_wait_s, halt=base.halt)
    parts = Parts(store=store, ui=ui, root=Path(ui_dir) if ui_dir is not None else None)
    ops = Telegram(adapters=adapters, parts=parts)
    return Built[Api](NAME, Api, ops, jobs=(Job(ASK_JOB, Period("monitor"), _none(adapters.ask), roles=SERVER),),
                      starts=(Start(RECONCILE, adapters.reconcile),))


def _none(step: Callable[[], None]) -> Callable[[], Moment | None]:
    def run() -> Moment | None:
        step()
        return None
    return run


__all__ = ["ASK_JOB", "NAME", "RECONCILE", "UI_WAIT", "build"]
