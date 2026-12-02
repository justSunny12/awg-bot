"""_host — сторона хоста модуля gw.mon: тег собранного модуля AWG (`host.awg_gen`) для показа модуля этого шлюза и
состояние юнита обвязки со слов systemd (`unit.state`) — первый такт после старта ждёт, пока она запускается.

Прочее железо и модуль ядра монитор берёт у `health`; проба выхода наружу — TCP из агента, не через службу хоста.
Отказ службы хоста — `kernel.host.HostRefused` как есть. Исполнение — `core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.core.host.model import AwgGen
from awgbot.core.unit.model import UnitState


class Host(Protocol):
    def awg_gen(self) -> AwgGen:
        """Поколение AmneziaWG хоста и тег собранного модуля (пусто — собирали не мы)."""
        ...

    def link_unit(self) -> UnitState:
        """Юнит обвязки шлюза со слов systemd; systemd не ответил — поля пусты."""
        ...


__all__ = ["Host"]
