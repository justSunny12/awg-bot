"""serves.py — исполнение порта нижнего модуля `identity.AdminProfile`: профиль администратора в
транзакции, где у участника появилась роль `admin` (принят код «первый», `identity.admin_ensure`,
`identity.admin_put`). Тело — операция `users.admin_ensure`: повтор ничего не меняет, её отказ
откатывает транзакцию вызывающего."""
from __future__ import annotations

from awgbot.agent.users.api import Api


class AdminProfile:
    def __init__(self, users: Api) -> None:
        self._users = users

    def __call__(self) -> None:
        self._users.admin_ensure()


__all__ = ["AdminProfile"]
