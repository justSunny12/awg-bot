"""items.py — слова очереди событий у агента: те же объекты, что в общих словах провода (`proto/eventq`),
и перевод адресата в строку таблицы.

В таблице `ev_outbox` адресат лежит ролью и номером участника; «держатели роли на момент доставки»
(`To.participant is None`) — номером 0.
"""
from __future__ import annotations

from typing import Final, cast

from awgbot.proto.eventq import (ACKED, DELIVERED, EXPIRED, FAILED, FAILED_NETWORK, FAILED_OTHER, NEW, OUTCOMES,
                                 REPLACED, STATES, Channel, Outcome, Role, State, To, Urgency)

ADMIN: Final = "admin"
CRITICAL: Final = "critical"
ROLE_WIDE: Final = ("admin",)                        # роли, которым можно сказать, не называя участника


def pid_of(to: To) -> int:
    """Номер участника строки: 0 — держатели роли."""
    return int(to.participant) if to.participant is not None else 0


def to_of(role: str, pid: int) -> To:
    """Адресат строки таблицы."""
    return To(cast(Role, role), int(pid) if pid > 0 else None)


__all__ = ["ACKED", "ADMIN", "CRITICAL", "Channel", "DELIVERED", "EXPIRED", "FAILED", "FAILED_NETWORK", "FAILED_OTHER",
           "NEW", "OUTCOMES", "Outcome", "REPLACED", "ROLE_WIDE", "Role", "STATES", "State", "To", "Urgency", "pid_of",
           "to_of"]
