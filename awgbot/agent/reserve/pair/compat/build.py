"""build.py — сборка совместимости сторон пары (`pair/compat`).

    compat = pair.compat.build.build(settings, zone, health, slots, configs, peers, migration, monotonic)

Аргументы — по договору: `settings` — `kernel.conf.Conf` (читается `reserve.model.READY`); `zone` —
`zone.api.Zone` (зовётся только `lack(0)` — план зоны); `health` — `health.api.Api` (`memory()`); `slots` —
`slots.api.Api` (`list()`: шлюз своей линии — `Slot.usable`); `configs` — `configs.api.Api` (`server_name()`);
`peers` — `peers.api.Api` (`ifaces()`: порты AWG пользователей); `migration` — `migration.api.Api` (`generation()`:
поколение AmneziaWG поставки); `monotonic() -> float` — монотонные часы кэша нехватки зоны. Ответ исполняет
`pair.compat.api.Compat`. Шагов старта, тактов, событий и записей нет: подпакет ничего не пишет.

Что нужно знать сверх договора:
- `zone_lack` читает план и память одним заходом не чаще `ZONE_CACHE_S` (600 с по `monotonic`): в кэше — нехватка
  плана (`plan`, `dnsmasq`, `python`, `webhook_port`; ответ `memory` от `zone.lack(0)` планом не считается) и
  доступная память в МБ (`health.memory() // 2**20`); память под размер базы — `core.zone.model.guest_need_mb`
  на каждый вызов против запомненной. Отказ службы хоста у `zone.lack` — `Shortage("plan")`; у `memory()` —
  память не узнать (памятью не отказывает);
- `mine()` спрашивает зону, только когда `READY` включено (иначе `zone=None`); поколение AmneziaWG —
  `migration.generation().target` (поколение поставки, а не применённое на хосте), отказ службы хоста — 0; порты — из
  `peers.ifaces()`: у основного интерфейса порт настройки установки (`declared`) и порт конфига (`port`), у
  интерфейса окна переезда — порт конфига; `None` и 0 отбрасываются, повторы — тоже, не больше четырёх; выпуск и
  линия — `proto.release.VERSION`, `LINE`;
- `peer(None, …)` — сторона без `st`: не готова, без шлюза, поколение 0, портов нет;
- `direction`: выпуск или линия любой стороны не читается — `version_unread`; линии разные — `release` с
  `side` той стороны, чья линия младше, и `need` — старшей линией (одинаково для обоих направлений);
  `not_ready` — сначала отдающая; `zone`, `older_reserve` — о принимающей (`version` — её выпуск, `other` —
  отдающей); у `no_gateway`, `awg_gen`, `pkg_stale` поля причины пусты;
- `after`: линию, которую не прочесть (своя цель `line` пуста, линия второй стороны пуста), не судит; `back` —
  цель старше установленного выпуска.
"""
from __future__ import annotations

from typing import Callable

from awgbot.agent.configs.api import Api as ConfigsApi
from awgbot.agent.health.api import Api as HealthApi
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.migration.api import Api as MigrationApi
from awgbot.agent.peers.api import Api as PeersApi
from awgbot.agent.reserve.pair.compat import api
from awgbot.agent.reserve.pair.compat.compat import Compat
from awgbot.agent.reserve.zone.api import Zone
from awgbot.agent.slots.api import Api as SlotsApi


def build(settings: Conf, zone: Zone, health: HealthApi, slots: SlotsApi, configs: ConfigsApi, peers: PeersApi,
          migration: MigrationApi, monotonic: Callable[[], float]) -> api.Compat:
    return Compat(settings, zone, health, slots, configs, peers, migration, monotonic)


__all__ = ["build"]
