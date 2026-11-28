"""needs.py — порты модуля users: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.access.model import ProfileId
from awgbot.agent.users.model import Leaving


class Dependents(Protocol):
    """Строки других модулей по профилю — порт: так удаление профиля стирает всё связанное с ним,
    как прежний каскад базы. Место порта — перечень исполнений (`Bind[tuple[Dependents, ...]]`
    конструктора), в порядке слоёв: `devices/serves.py`, `blocks/serves.py`, `traffic/serves.py`,
    `subscription/serves.py`, `routing/serves.py`; модуль, у которого появятся строки по профилю,
    встаёт в перечень своим исполнением. Зовётся в транзакции `remove`, до удаления строки
    профиля. Исполнение не отказывает из-за того, что у него есть данные по профилю: оно их
    убирает (с архивом, где он положен); его сбой откатывает снятие целиком."""

    def profile_leaving(self, profile: ProfileId, why: Leaving, heir: ProfileId | None) -> None:
        """Профиль уходит: свои строки по нему — в архив и прочь. `heir` — профиль-наследник
        (держатель стал владельцем): что наследуется (личный список адресов) — переносится ему."""


__all__ = ["Dependents"]
