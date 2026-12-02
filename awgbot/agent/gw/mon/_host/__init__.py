"""_host — сторона хоста модуля gw.mon: тег собранного модуля AWG (`host.awg_gen`) для показа модуля этого шлюза.

Прочее железо и модуль ядра монитор берёт у `health`; проба выхода наружу — TCP из агента, не через службу хоста.
Отказ службы хоста — `kernel.host.HostRefused` как есть. Исполнение — `core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.core.host.model import AwgGen


class Host(Protocol):
    def awg_gen(self) -> AwgGen:
        """Поколение AmneziaWG хоста и тег собранного модуля (пусто — собирали не мы)."""
        ...


__all__ = ["Host"]
