"""needs.py — порты модуля blocks: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.access.model import ProfileId


class Pauses(Protocol):
    """Чья идущая приостановка профиля — порт; исполнение — `subscription/serves.py::Pauses` (чтение своей
    строки, без записи). Нужен показу причин: `paused` от приостановки администратора под одной тихой
    ручной причиной пользователю и держателю не показывается (`model.Closure`)."""

    def by_admin(self, profile: ProfileId) -> bool:
        """Идёт приостановка администратора — срочная или открытая. Нет строки срока, не идёт,
        идёт приостановка владельца — `False`."""


__all__ = ["Pauses"]
