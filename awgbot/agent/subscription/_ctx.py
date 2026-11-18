"""_ctx.py — что частям модуля subscription отдаёт сборка: хранилище, часы, настройки, выпуск событий,
актор вызова, договоры нижних, поставщик слов письма-ответа."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from awgbot.agent.access import api as access_api
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.subscription._words import Words
from awgbot.agent.subscription.store import Store
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api


@dataclass(frozen=True)
class Ctx:
    store: Store
    clock: Clock
    conf: Conf
    events: Emitter
    actor: Callable[[], str | None]
    users: users_api.Api
    devices: devices_api.Api
    blocks: blocks_api.Api
    traffic: traffic_api.Api
    mail: mail_api.Api
    access: access_api.Api
    words: Words


__all__ = ["Ctx"]
