"""serves.py — исполнение порта нижнего модуля `users.Dependents`: срок, отсрочка и приостановка
уходящего профиля — в историю (причина закрытия — почему профиль уходит), строки прочь. Не отказывает
из-за своих данных — убирает их. Строится над `Api`, который отдала `subscription/build.py`: тело —
закрытая часть исполнителя этого модуля."""
from __future__ import annotations

from awgbot.agent.access.model import ProfileId
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.subscription.api import Api
from awgbot.agent.subscription.ops import Subscription
from awgbot.agent.users.model import Leaving


class Dependents:
    def __init__(self, subscription: Api) -> None:
        if not isinstance(subscription, Subscription):
            raise AssemblyError("subscription ports: executor of another assembly")
        self._subscription = subscription

    def profile_leaving(self, profile: ProfileId, why: Leaving, heir: ProfileId | None) -> None:
        self._subscription._profile_leaving(profile, why)


__all__ = ["Dependents"]
