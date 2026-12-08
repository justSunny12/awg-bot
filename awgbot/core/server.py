"""server.py — сборка службы хоста: какие модули в неё входят и в каком порядке.

Единственное место, где встречаются исполнители модулей: каждый модуль отдаёт `build.py::build`
(`os/base.py`), сборка зовёт их по порядку и отдаёт собранное диспетчеру (`dispatch.py`).
Порядок — порядок шагов жизни процесса: принятое состояние файервола встаёт раньше транзита,
транзит — раньше резолверов; остановка идёт в обратном порядке.

Сборщики зовутся все, а в службу хоста входят только операции роли хоста (`Base.role`):
модуль без операций роли — без операций и без шагов жизни (`dispatch.assemble`).

Значения обвязки маршрутизации хоста держит `route`, а таблицу перехвата DNS по ним ставит `dns`:
сборка заводит их одни и отдаёт обоим — тела модулей друг друга не импортируют.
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

Build = Callable[[Base], Built]
ORDER: Final[tuple[Build, ...]] = (iface.build, files.build, fw.build, route.build, dns.build, unit.build, link.build,
                                   job.build, lan.build, host.build, net.build, update.build)


def build(base: Base) -> Core:
    """Служба хоста над `base`: все модули."""
    values = route.hostenv(base)
    shared: dict[Build, Build] = {route.build: lambda b: route.build(b, values=values),
                                  dns.build: lambda b: dns.build(b, values=values)}
    # принятые образы пишутся подменой в каталог основания — его остатки убирает тот же старт
    return assemble([shared.get(make, make)(base) for make in ORDER], role=base.role,
                    staged=(str(base.desired.root),))
