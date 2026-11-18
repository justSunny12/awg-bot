"""server.py — сборка службы хоста: какие модули в неё входят и в каком порядке.

Единственное место, где встречаются исполнители модулей: каждый модуль отдаёт `build.py::build`
(`os/base.py`), сборка зовёт их по порядку и отдаёт собранное диспетчеру (`dispatch.py`).
Порядок — порядок шагов жизни процесса: принятое состояние файервола встаёт раньше транзита,
транзит — раньше резолверов; остановка идёт в обратном порядке.

Сборка гостевой зоны (`core/guest.py`) берёт здесь же модули, которые исполняются в зоне, —
теми же функциями, над хостом и путями зоны.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.core.dispatch import Core, assemble
from awgbot.core.dns import build as dns
from awgbot.core.files import build as files
from awgbot.core.fw import build as fw
from awgbot.core.host import build as host
from awgbot.core.iface import build as iface
from awgbot.core.job import build as job
from awgbot.core.lan import build as lan
from awgbot.core.link import build as link
from awgbot.core.net import build as net
from awgbot.core.os.base import Base, Built
from awgbot.core.route import build as route
from awgbot.core.unit import build as unit
from awgbot.core.update import build as update
from awgbot.core.zone import build as zone_module

Build = Callable[[Base], Built]
ORDER: Final[tuple[Build, ...]] = (iface.build, files.build, fw.build, route.build, dns.build, unit.build, link.build,
                                   job.build, zone_module.build, lan.build, host.build, net.build, update.build)
# модули, которые исполняются в процессе гостевого экземпляра над его зоной
ZONE: Final[tuple[Build, ...]] = (iface.build, fw.build, route.build, host.build)


def build(base: Base) -> Core:
    """Служба хоста над `base`: все модули."""
    return assemble([make(base) for make in ORDER])


def zone(base: Base) -> dict[str, Built]:
    """Модули сборки гостевой зоны над `base` (`base.zone`): имя модуля → собранный модуль."""
    return {b.module: b for b in (make(base) for make in ZONE)}
