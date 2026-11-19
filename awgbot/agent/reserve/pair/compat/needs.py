"""needs.py — что подпакет совместимости берёт у соседей: доли их договоров, которые он зовёт.

Сборка модуля подставляет сами модули (у них методов больше); тестам — подставные по этим протоколам.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.agent.slots.model import Slot
from awgbot.proto.types import Bytes, Port


class Health(Protocol):
    def memory(self) -> Bytes | None:
        """Доступная память сейчас; `None` — не узнать."""


class Slots(Protocol):
    def list(self) -> Sequence[Slot]:
        """Все слоты; шлюз своей линии — `Slot.usable`."""


class Configs(Protocol):
    def server_name(self) -> str:
        """Имя этого сервера в приложении."""

    def client_ports(self) -> Sequence[Port]:
        """Порты AWG пользователей: основного интерфейса и второго интерфейса переезда профилей, если он есть."""

    def awg_gen(self) -> int:
        """Поколение AmneziaWG хоста (по версии `awg` у службы хоста); не узнать — 0."""


__all__ = ["Configs", "Health", "Slots"]
