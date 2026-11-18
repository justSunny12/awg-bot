"""_host — сторона хоста модуля firewall: таблица `inet awg_bot_guard` у службы хоста (`fw.host_*`),
внешние интерфейсы хоста (`route.default_devs`), вторые владельцы правил (`host.fw_rivals`).

Что ставить, решает модуль (одна спецификация `HostSpec`); служба хоста рендерит, проверяет и ставит,
держит принятую спецификацию и срок пробы. Отказ службы хоста — `kernel.host.HostRefused` как есть:
«не узнать» — не «таблицы нет». Исполнение — `core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.fw.model import HostPut, HostSet, HostSpec, HostState, Relay, SetLive
from awgbot.core.host.model import Rivals


class Host(Protocol):
    def put(self, spec: HostSpec) -> HostPut:
        """Поставить таблицу принятой (`fw.host_put`)."""
        ...

    def try_(self, spec: HostSpec, seconds: int) -> None:
        """Пробная таблица на срок (`fw.host_try`)."""
        ...

    def try_end(self) -> bool:
        """Снять пробу сейчас (`fw.host_try_end`); `False` — пробы не было."""
        ...

    def state(self) -> HostState: ...

    def set_live(self, name: HostSet) -> SetLive:
        """Набор таблицы в ядре по имени (`fw.host_set`)."""
        ...

    def accepted(self) -> HostSpec | None:
        """Принятая спецификация; `None` — принятой ещё нет."""
        ...

    def render(self, spec: HostSpec) -> str: ...

    def relay(self) -> Relay: ...

    def default_devs(self) -> Sequence[str]:
        """Устройства маршрутов по умолчанию основной таблицы — внешние интерфейсы хоста."""
        ...

    def rivals(self) -> Rivals: ...


__all__ = ["Host"]
