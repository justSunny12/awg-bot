"""needs.py — что подпакет берёт у нижних модулей (доли их договоров): выбор активного, замер и сроки автомата у
`routing`, линк пары у `peers`, свои шлюзы у `slots`, пересборка таблицы файервола у `firewall`."""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.firewall.model import Synced
from awgbot.agent.peers.model import LinkLive
from awgbot.agent.routing.model import Active, Engine, Mark, Monitor, SlotHealth, Verdict
from awgbot.agent.slots.model import Slot, SlotId
from awgbot.proto.types import IfName, Net4


class Routing(Protocol):
    def active(self) -> Active:
        """Какой слот несёт трафик."""

    def slots(self) -> list[SlotHealth]:
        """Живость слотов выбора по замерам такта."""

    def engine(self) -> Engine:
        """Включён ли и работает ли доступ."""

    def release(self, slot: SlotId) -> None:
        """Слот уходит: трафик с него — на другой живой."""

    def probe_via(self, link: IfName, mark: Mark | None, standby: bool) -> Verdict:
        """Замер через таблицу запасного слота."""

    def monitor(self) -> Monitor:
        """Числа автомата: `min_interval` — наименьший интервал переключений (до какого момента слот «шлюзы второго
        сервера» несёт трафик), `standby_probe` — срок замера ждущего запасного."""


class Peers(Protocol):
    def link_live(self, iface: IfName) -> LinkLive:
        """Линк пары со слов ядра."""

    def link_allowed_put(self, iface: IfName, nets: list[Net4]) -> None:
        """Разрешённые адреса пира линка — в ядре."""


class Slots(Protocol):
    def list(self) -> list[Slot]:
        """Свои слоты шлюзов."""


class Firewall(Protocol):
    def sync(self) -> Synced:
        """Пересобрать таблицу файервола по разделам (`firewall.sync`)."""


__all__ = ["Firewall", "Peers", "Routing", "Slots"]
