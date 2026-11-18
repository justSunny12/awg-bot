"""_ctx.py — что частям модуля traffic отдаёт сборка: хранилище, часы, настройки, выпуск событий,
сторона хоста, договоры нижних и места своих портов. Места портов берутся при вызове, а не при сборке."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.peers import api as peers_api
from awgbot.agent.traffic._host import Host
from awgbot.agent.traffic.api import Links, Replica
from awgbot.agent.traffic.store import Store
from awgbot.agent.users import api as users_api


@dataclass(frozen=True)
class Ctx:
    store: Store
    clock: Clock
    conf: Conf
    events: Emitter
    host: Host
    users: users_api.Api
    devices: devices_api.Api
    peers: peers_api.Ifaces
    health: health_api.Api
    blocks: blocks_api.Api
    links: Bind[Links]
    replica: Bind[Replica]
    monotonic: Callable[[], float]


__all__ = ["Ctx"]
