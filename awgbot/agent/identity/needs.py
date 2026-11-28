"""needs.py — порты модуля identity: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.identity.model import Claimed


class Completes(Protocol):
    """Достройщик назначения кода — порт к владельцу цели; место порта — на каждое назначение
    (`Mapping[TargetPurpose, Bind[Completes]]` конструктора). Исполнение: `profile` —
    `people/serves.py::Invites`, `holder` — `devices/serves.py::Handovers`."""

    def __call__(self, claimed: Claimed) -> None:
        """Довести код до дела в транзакции `claim`. Нельзя — `ApiError` (`failed{has_access}`,
        `failed{target_gone}` и отказы владельца цели): `claim` откатывается целиком."""


__all__ = ["Completes"]
