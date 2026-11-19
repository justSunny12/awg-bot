"""build.py — сборка совместимости сторон пары (`pair/compat`).

    compat = pair.compat.build.build(settings, zone, health, slots, configs, clock)

Аргументы — по договору: `settings` — `kernel.conf.Conf` (читается `reserve.model.READY`); `zone` —
`zone.api.Zone` (зовётся только `lack(0)` — план зоны); `health` — `memory()`; `slots` — `list()` (шлюз своей линии
— `Slot.usable`); `configs` — `server_name()`, `client_ports()`, `awg_gen()` (протоколы — `pair.compat.needs`);
`clock` — `kernel.clock.Clock`. Ответ исполняет `pair.compat.api.Compat`. Шагов старта, тактов, событий и записей
нет: подпакет ничего не пишет.

Шов сверх договора: `monotonic() -> float` (необязательный, ключевой; по умолчанию `time.monotonic`) — часы кэша
нехватки зоны.

Что нужно знать сверх договора:
- `zone_lack` читает план и память одним заходом не чаще `ZONE_CACHE_S` (600 с по `monotonic`): в кэше — нехватка
  плана (`plan`, `dnsmasq`, `python`, `webhook_port`; ответ `memory` от `zone.lack(0)` планом не считается) и
  доступная память в МБ (`health.memory() // 2**20`); память под размер базы — `core.zone.model.guest_need_mb`
  на каждый вызов против запомненной. Отказ службы хоста у `zone.lack` — `Shortage("plan")`; у `memory()` —
  память не узнать (памятью не отказывает);
- `mine()` спрашивает зону, только когда `READY` включено (иначе `zone=None`); `awg_gen()` с отказом службы хоста
  — 0; порты 0 отбрасываются, не больше четырёх; выпуск и линия — `proto.release.VERSION`, `LINE`;
- `peer(None, …)` — сторона без `st`: не готова, без шлюза, поколение 0, портов нет;
- `direction`: выпуск или линия любой стороны не читается — `version_unread`; линии разные — `release` с
  `side` той стороны, чья линия младше, и `need` — старшей линией (одинаково для обоих направлений);
  `not_ready` — сначала отдающая; `zone`, `older_reserve` — о принимающей (`version` — её выпуск, `other` —
  отдающей); у `no_gateway`, `awg_gen`, `pkg_stale` поля причины пусты;
- `after`: линию, которую не прочесть (своя цель `line` пуста, линия второй стороны пуста), не судит; `back` —
  цель старше установленного выпуска.
"""
from __future__ import annotations

import time
from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.reserve.pair.compat import api
from awgbot.agent.reserve.pair.compat.compat import Compat
from awgbot.agent.reserve.pair.compat.needs import Configs, Health, Slots
from awgbot.agent.reserve.zone.api import Zone


def build(settings: Conf, zone: Zone, health: Health, slots: Slots, configs: Configs, clock: Clock, *,
          monotonic: Callable[[], float] = time.monotonic) -> api.Compat:
    return Compat(settings, zone, health, slots, configs, clock, monotonic=monotonic)


__all__ = ["build"]
