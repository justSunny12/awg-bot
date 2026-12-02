"""serves.py — исполнения портов нижних модулей. `users.Dependents`: срок, отсрочка и приостановка
уходящего профиля — в историю (причина закрытия — почему профиль уходит), строки прочь; не отказывает
из-за своих данных — убирает их. `blocks.Pauses`: идёт ли приостановка администратора — чтение своей
строки без записи и без своего снимка (зовётся из снимка или транзакции блокировок на том же
соединении). Строятся над `Api`, который отдала `subscription/build.py`: тело — закрытая часть
исполнителя этого модуля."""
from __future__ import annotations

from awgbot.agent.access.model import ProfileId
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.subscription.api import Api
from awgbot.agent.subscription.ops import Subscription
from awgbot.agent.users.model import Leaving


def _own(subscription: Api) -> Subscription:
    if not isinstance(subscription, Subscription):
        raise AssemblyError("subscription ports: executor of another assembly")
    return subscription


class Dependents:
    def __init__(self, subscription: Api) -> None:
        self._subscription = _own(subscription)

    def profile_leaving(self, profile: ProfileId, why: Leaving, heir: ProfileId | None) -> None:
        self._subscription._profile_leaving(profile, why)


class Pauses:
    def __init__(self, subscription: Api) -> None:
        self._subscription = _own(subscription)

    def by_admin(self, profile: ProfileId) -> bool:
        return self._subscription._admin_paused(profile)


__all__ = ["Dependents", "Pauses"]
