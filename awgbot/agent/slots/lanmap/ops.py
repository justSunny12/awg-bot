"""ops.py — адреса в туннеле для локальных сетей шлюзов: почему выключены, записи
таблицы `inet awg_lan_map`, пары для экранов, перевод записей SMB, сверка таблицы
и политики слотов, такт и старт.

Тела — функциями по частям (`_space`, `_sync`); здесь — исполнитель с прежними
именами для прежнего слоя.
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.slots.lanmap import _space, _sync
from awgbot.agent.slots.link._ports import Ports
from awgbot.agent.slots.link.live import Live
from awgbot.agent.slots.link.store import Store

__all__ = ["LanMap"]


class LanMap:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports
        self.live: Final = ports.live if ports.live is not None else Live()
        self.errs: Final[dict[str, str]] = self.live.lan_errs   # отказ по месту, уже сказанный в журнал

    @property
    def ticks(self) -> int:
        """Такты живости с начала процесса."""
        return self.live.lan_ticks

    @ticks.setter
    def ticks(self, n: int) -> None:
        self.live.lan_ticks = n

    # ── пространство и записи ───────────────────────────────────────────────
    def lan_off(self, slots: Any = None) -> tuple[str, str]:
        return _space.lan_off(self, slots)

    def space_problem(self) -> str:
        """Причина, по которой адреса в туннеле выключены целиком, или "" (lan_off)."""
        return self.p.h.lan_off()[0]

    def split(self, gw: Any) -> tuple[list[tuple[str, str]], list[dict[str, Any]]]:
        return _space.lan_split(self, gw)

    def entries(self) -> list[Any]:
        return _space.entries(self)

    def twins(self, gw: Any, slots: Any = None) -> list[tuple[str, str]]:
        return _space.twins(self, gw, slots)

    def space_card(self, gw: Any) -> dict[str, Any]:
        return _space.space_card(self, gw)

    def items_twinned(self, gw: Any, items: Any) -> list[dict[str, Any]]:
        return _space.items_twinned(self, gw, items)

    # ── сверка ──────────────────────────────────────────────────────────────
    def log_once(self, key: str, err: str, fmt: str, *args: Any) -> None:
        _sync.log_once(self, key, err, fmt, *args)

    def ensure(self, slot_policy: bool = True) -> bool:
        return _sync.ensure(self, slot_policy)

    def table_ok(self) -> None:
        _sync.table_ok(self)

    def tick(self, slot_policy: bool = True) -> None:
        _sync.tick(self, slot_policy)

    def up(self) -> bool:
        return _sync.up(self)

    def startup(self) -> None:
        """Старт бота: таблицы слотов и awg_lan_map — на место до первого такта."""
        self.ensure()
