"""needs.py — порты модуля configs: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.configs.model import ProtocolId
from awgbot.proto.types import IfName, Net4


class Lan(Protocol):
    """Порт у configs; привязка — `slots`. Пространство адресов локальных сетей в туннеле: конфиг собирается в одном
    чтении — событием не снять."""

    def nets(self) -> list[Net4]:
        """Сети пространства; пусто — адреса в туннеле выключены или пространство неисправно."""


class Generation(Protocol):
    """Порт у configs; привязка — `migration` (`migration/serves.py`)."""

    def protocol_id(self, iface: IfName) -> ProtocolId | None:
        """Идентификатор протокола для пиров этого интерфейса; `None` — как у установки (`app.awg.protocol_id`)."""
