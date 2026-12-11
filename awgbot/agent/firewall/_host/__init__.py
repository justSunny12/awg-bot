"""_host — сторона хоста модуля firewall: таблица `inet awg_bot_guard` у службы хоста (`fw.host_*`),
внешние интерфейсы хоста (`route.default_devs`), вторые владельцы правил (`host.fw_rivals`), служба nftables
(`unit.state`).

Что ставить, решает модуль (одна спецификация `HostSpec`); служба хоста рендерит, проверяет и ставит,
держит принятую спецификацию. Отказ службы хоста — `kernel.host.HostRefused` как есть:
«не узнать» — не «таблицы нет». Исполнение — `core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.fw.model import HostPut, HostSet, HostSpec, HostState, SetLive
from awgbot.core.host.model import Rivals
from awgbot.core.unit.model import UnitState


class Host(Protocol):
    def put(self, spec: HostSpec) -> HostPut:
        """Поставить таблицу принятой (`fw.host_put`)."""
        ...

    def state(self) -> HostState: ...

    def set_live(self, name: HostSet) -> SetLive:
        """Набор таблицы в ядре по имени (`fw.host_set`)."""
        ...

    def accepted(self) -> HostSpec | None:
        """Принятая спецификация; `None` — принятой ещё нет."""
        ...

    def default_devs(self) -> Sequence[str]:
        """Устройства маршрутов по умолчанию основной таблицы — внешние интерфейсы хоста."""
        ...

    def rivals(self) -> Rivals: ...

    def nftables(self) -> UnitState:
        """Служба nftables дистрибутива со слов systemd (`unit.state`); не ответил — поля пусты."""
        ...


__all__ = ["Host"]
