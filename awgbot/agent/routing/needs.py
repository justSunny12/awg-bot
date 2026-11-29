"""needs.py — порты модуля routing: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.proto.types import Net4


class Nat(Protocol):
    """Порт у routing; привязка — `firewall` (маскарад подсетей пользователей держит его таблица). Нужен слою
    самопроверки обвязки в том же вызове."""

    def covers(self, subnet: Net4) -> bool | None:
        """Маскарад подсети стоит в принятой таблице; `None` — не узнать."""


class Provisioning(Protocol):
    """Порт у routing; привязка — `backups` (итог восстановления из копии просит развернуть обвязку доступа через
    шлюзы, разворачивает её такт `backups.restore_provision`). Нужен ответу `engine`: пока развёртывание не
    кончилось, отказ самопроверки — `why = provisioning`, а не поломка."""

    def pending(self) -> bool:
        """Просьба развернуть обвязку поднята, а такт развёртывания её ещё не снял (ни удачей, ни отказом)."""
