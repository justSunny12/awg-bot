"""Политика маршрутизации и таблица адресов в туннеле в модели хоста сервера: что агент поставил на хост для
слотов шлюзов.

Образ политики — таблица фичи и таблицы слотов (слот → линк его маршрута); таблица адресов в туннеле — записи,
пространство и префиксы, как их отдал агент. Маршрут слота в линк, которого в ядре нет, на хост не встаёт: образ
принят, часть — в `missed` с причиной `no_link`, как у настоящей службы (такт агента поставит её позже).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.route.model import LanEntry, LanPrefix, PolicyMiss, PolicyResult
from awgbot.proto.errors import HostRefusal


@dataclass
class PolicyHost:
    """Поставленное на хост для слотов: таблица фичи (`table`; не заводилась — `None`), маршруты таблиц слотов
    (номер слота → линк) и таблица адресов в туннеле (`lanmap`; нет в ядре — `None`). `link_up` — поднят ли линк
    в ядре (ставит модель хоста сервера: линки — её факт)."""
    table: int | None = None
    slots: dict[int, str] = field(default_factory=dict)
    lanmap: tuple[tuple[LanEntry, ...], str, tuple[LanPrefix, ...]] | None = None
    link_up: Callable[[str], bool] = lambda link: False

    def _table(self, table: int, op: str) -> None:
        """Таблица у всех правок одна: первая правка её заводит, другая — отказ `invalid`."""
        if self.table is None:
            self.table = int(table)
        elif self.table != int(table):
            raise HostRefused(HostRefusal(op=op, code="invalid", why="table", detail="", path="table"))

    # ── ответы ──────────────────────────────────────────────────────────────
    def slot_put(self, table: int, slot: int, link: str, via: str | None) -> PolicyResult:
        """`route.slot_put`: таблица слота с маршрутом в его линк и правило «бит слота → таблица»."""
        self._table(table, "route.slot_put")
        changed = self.slots.get(int(slot)) != str(link)
        self.slots[int(slot)] = str(link)
        missed = () if self.link_up(str(link)) else (
            PolicyMiss(part="slot_route", slot=int(slot), why="no_link"),)
        return PolicyResult(changed=changed, missed=missed)

    def lanmap_put(self, entries: tuple[LanEntry, ...], space: str, prefixes: tuple[LanPrefix, ...]) -> bool:
        """`route.lanmap_put`: таблица целиком; тот же образ — хост не трогается; записей нет — таблица снята."""
        image = (tuple(entries), str(space), tuple(prefixes)) if entries else None
        changed, self.lanmap = image != self.lanmap, image
        return changed

    def lanmap_present(self) -> bool:
        """`route.lanmap_present`: стоит ли таблица в ядре."""
        return self.lanmap is not None


ROUTE_ANSWERS: dict[str, str] = {
    "route.slot_put": "slot_put", "route.lanmap_put": "lanmap_put", "route.lanmap_present": "lanmap_present",
}

__all__ = ["PolicyHost", "ROUTE_ANSWERS"]
