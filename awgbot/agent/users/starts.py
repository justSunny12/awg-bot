"""starts.py — шаги старта модуля users.

- `users.service_profile` — служебный профиль есть всегда (на нём стоят пиры ядра, которых сервер не
  заводил): нет — заводится, один раз на базу, с пустым именем (слово подставляет показ). Шаг до
  подъёма сокета и обязательный: без служебного профиля сверке пиров некуда класть чужой пир.
- `users.admin_profile` — страховка профиля администратора (`users.admin_ensure`): роль заводит его
  в своей транзакции (порт `identity.AdminProfile`), но база прошлой версии или копия могли прийти
  с участником-администратором без профиля. Администратора нет — шаг ничего не делает.

Оба сначала читают: повтор на заведённом ничего не пишет и не будит чужие такты.
"""
from __future__ import annotations

import logging

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.users.api import Api
from awgbot.agent.users.model import NO_ADMIN
from awgbot.agent.users.store import Store
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent")


def service_profile(store: Store, clock: Clock) -> None:
    with store.tx(immediate=True):
        if store.service() is not None:
            return
        profile = store.insert("", 0, clock.moment(), state="active", service=True)
    log.info("служебный профиль %d заведён", profile)


def admin_profile(api: Api) -> None:
    try:
        api.admin_ensure()
    except ApiError as e:
        if e.name != "failed" or e.data.get("why") != NO_ADMIN:
            raise


__all__ = ["admin_profile", "service_profile"]
