"""_host.py — отказ гостевому экземпляру у операций слотов над хостом.

Скрипт линка, файервол сервера и резолвер администратора — хост основы: гостевой
экземпляр второго сервера ими не управляет. Прежний слой закрывал эти действия
гостю загородкой бота; операция договора идёт мимо неё, поэтому отказывает сама —
до тела, хост не тронут.
"""
from __future__ import annotations

from awgbot.agent.slots.model import GUEST
from awgbot.proto.errors import ApiError


def host_only(guest: bool) -> None:
    """Гостевой экземпляр — `failed{why: guest}`; иначе ничего."""
    if guest:
        raise ApiError("failed", {"why": GUEST})
