"""_host — сторона хоста модуля health: что модулю нужно от службы хоста.

Замеры, загрузка, модуль ядра AWG, железо платы — чтения `host.*`; агент файлов ядра не читает. Юниты частей
(включены ли на автозагрузку) — `unit.state`. Отказ
службы хоста — `kernel.host.HostRefused` как есть: тело решает, что это значит («не узнать» — поле
`None` или отказ операции). Исполнение — `core.Core` над клиентом службы хоста (одно на все роли).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.core.host.model import AwgModule, Boot, Kernels, Metrics, Smart
from awgbot.core.unit.model import UnitName, UnitState


class Host(Protocol):
    def boot(self) -> Boot:
        """Загрузка хоста (`host.boot`)."""
        ...

    def metrics(self) -> Metrics:
        """Сырые замеры одним чтением (`host.metrics`)."""
        ...

    def awg_module(self) -> AwgModule:
        """Модуль amneziawg для запущенного ядра (`host.awg_module`)."""
        ...

    def throttled(self) -> int | None:
        """Слово питания платы (`host.throttled`); `None` — спросить нечем."""
        ...

    def smart(self, dev: str) -> Smart | None:
        """Вердикт SMART устройства (`host.smart`); `None` — вердикта нет."""
        ...

    def kernels(self) -> Kernels:
        """Покрытие установленных ядер модулем AWG (`host.kernels`)."""
        ...

    def unit_state(self, name: UnitName) -> UnitState:
        """Юнит со слов systemd (`unit.state`); systemd не ответил — поля пусты."""
        ...


__all__ = ["Host"]
