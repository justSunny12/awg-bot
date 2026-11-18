"""build.py — сборка модуля channels.telegram.

    tg: Plug[telegram_api.TgExec] = Plug(telegram_serves.NoExec())     # исполняет бот — ставит провод
    ui: Plug[telegram_api.Ui] = Plug(telegram_serves.NoUi())
    tg_pair: Bind[telegram_api.Pair] = Bind("channels.telegram.pair")
    telegram = telegram_build.build(base, host=telegram_host.Core(host), tg=tg, ui=ui, pair=tg_pair,
                                    net=telegram_net.Ripe(), ui_dir=paths.data / "ui-wait")
    …
    tg_pair.put(reserve_serves.TelegramPair(reserve.api))   # сервер; шлюз и сервер без пары — telegram_serves.NoPair()
    dialog.put(telegram_serves.Dialog(telegram.api))        # порт `notify.eventq.Dialog`, во всех ролях

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу `_host.Host`);
- `tg`, `ui` — места `Plug` портов, которые исполняет бот (провод агента ставит заглушку по соединению
  бота и снимает её с соединением; без бота — `NoExec`, `NoUi`);
- `pair` — место порта `Pair` (берётся не раньше шагов старта и тактов);
- `net` — сеть модуля (`_net.Ripe()`; тестам — по протоколу `_net.Net`);
- `ui_dir` — каталог ждущих частей интерфейса (`/var/lib/awg-bot/ui-wait`); не назван — часть не ждёт
  бота: не подключён — `failed{why: no_part}`;
- `monotonic` — монотонные часы срока в `adapter_put`; `name_wait_s` — сам срок (умолчание
  `_adapter.NAME_WAIT_S`, 60 с), за который бот на новом токене называет себя: срок идёт от передачи
  токена службе хоста, `adapter_put` ждёт ответа бота `Ui.identity` — его спрашивает `adapter_up`,
  которую провод агента зовёт после привета бота (тестам — подставные часы, а `adapter_up` зовёт
  подставная служба хоста, когда «перезапускает» бота).

Шаг старта `channels.telegram.want_default`: в роли без пары (`Pair.paired()` ложно) желаемое
Telegram — `poll` (адаптера может не быть: желаемое ждёт бота, шаг не сбой). Такты — `jobs.py`
(только у сервера). Адаптер в сборке не нужен: его нет — разница только в `adapter().on`.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from awgbot.agent.channels.telegram._adapter import NAME_WAIT_S, Adapters
from awgbot.agent.channels.telegram._handover import Handover
from awgbot.agent.channels.telegram._host import Host
from awgbot.agent.channels.telegram._learn import Learn
from awgbot.agent.channels.telegram._net import Net
from awgbot.agent.channels.telegram._pool import Pools
from awgbot.agent.channels.telegram._ui import Parts
from awgbot.agent.channels.telegram.api import Api, Pair, TgExec, Ui
from awgbot.agent.channels.telegram.jobs import jobs
from awgbot.agent.channels.telegram.model import Want
from awgbot.agent.channels.telegram.ops import Telegram
from awgbot.agent.channels.telegram.store import Store
from awgbot.agent.kernel.wiring import Base, Bind, Built, Plug, Start

NAME = "channels.telegram"


def build(base: Base, *, host: Host, tg: Plug[TgExec], ui: Plug[Ui], pair: Bind[Pair], net: Net,
          ui_dir: str | Path | None = None, monotonic: Callable[[], float] = time.monotonic,
          name_wait_s: float = NAME_WAIT_S) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    pools = Pools(store=store, conf=base.conf, clock=base.clock, events=base.events, net=net, pair=pair)
    learn = Learn(store=store, conf=base.conf, clock=base.clock, host=host, pair=pair, pools=pools)
    ops = Telegram(handover=Handover(tg=tg, pair=pair),
                   adapters=Adapters(store=store, host=host, ui=ui, monotonic=monotonic, wait_s=name_wait_s),
                   parts=Parts(store=store, ui=ui, root=Path(ui_dir) if ui_dir is not None else None),
                   pools=pools, store=store, events=base.events, pair=pair, timer=base.timer)

    def want_default() -> None:
        if not pair.get().paired():
            ops.want_put(Want(mode="poll"))

    return Built[Api](NAME, Api, ops, jobs=jobs(pools, learn),
                      starts=(Start("channels.telegram.want_default", want_default),))


__all__ = ["NAME", "build"]
