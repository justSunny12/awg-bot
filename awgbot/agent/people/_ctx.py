"""_ctx.py — что частям модуля people отдаёт сборка: ядро (транзакция сценария), настройки, выпуск
событий, актор вызова, договоры нижних. Своих данных у модуля нет."""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Callable, Final

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api

MODULE: Final = "people"


@dataclass(frozen=True)
class Ctx:
    kernel: Kernel
    conf: Conf
    events: Emitter
    actor: Callable[[], str | None]
    users: users_api.Api
    devices: devices_api.Api
    blocks: blocks_api.Api
    traffic: traffic_api.Api
    subscription: subscription_api.Api
    identity: identity_api.Api

    def tx(self) -> AbstractContextManager[object]:
        """Транзакция сценария: шаги нижних — её части; отказ любого шага откатывает все, события
        уходят только с коммитом. Замок записи — с первой строки: сценарий читает, решает и пишет."""
        return self.kernel.tx(immediate=True, owner=MODULE)


__all__ = ["Ctx", "MODULE"]
