"""Политика маршрутизации и таблица адресов в туннеле в модели хоста сервера: что агент поставил на хост для
слотов шлюзов, и куда по этой политике уходит зонд наружу.

Образ политики — таблица фичи, правило метки доступа, маршрут таблицы доступа (линк несущего слота), таблицы
слотов (слот → линк его маршрута) и подрезка MSS; таблица адресов в туннеле — записи, пространство и префиксы, как
их отдал агент. Маршрут в линк, которого в ядре нет, на хост не встаёт: образ принят, часть — в `missed` с причиной
`no_link`, как у настоящей службы (такт агента поставит её позже).

Зонд наружу (`route.probe`) идёт тем путём, куда его ведёт метка по поставленной политике: метка доступа — в линк
маршрута таблицы доступа (правила метки нет — метка никуда не ведёт), бит слота — в линк его таблицы. Пройдёт ли он
через линк — факт хоста (`through`: линк поднят и провод до шлюза цел), а не ответ, выбранный заранее.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.route.model import LanEntry, LanPrefix, PolicyMiss, PolicyResult, PolicyState, Probe, ProbeTarget
from awgbot.core.route.model import SlotState as RouteSlot
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import IfName

PROBE_MS = 12                                  # задержка удачного зонда


def _bad_table(op: str) -> HostRefused:
    return HostRefused(HostRefusal(op=op, code="invalid", why="table", detail="", path="table"))


@dataclass
class PolicyHost:
    """Поставленное на хост для слотов: таблица фичи (`table`; не заводилась — `None`), правило «метка доступа →
    таблица» (`mark`; нет — `None`), маршрут таблицы доступа (`active` — линк), маршруты таблиц слотов (номер слота →
    линк), линки с подрезкой MSS и таблица адресов в туннеле (`lanmap`; нет в ядре — `None`). `link_up` — поднят ли
    линк в ядре, `through` — проходит ли через него трафик наружу (ставит модель хоста сервера: линки и провода — её
    факт). `probes` — зонды по порядку: (метка, линк пути; путь никуда не ведёт — `None`)."""
    table: int | None = None
    mark: int | None = None
    active: str | None = None
    slots: dict[int, str] = field(default_factory=dict)
    clamps: list[str] = field(default_factory=list)
    lanmap: tuple[tuple[LanEntry, ...], str, tuple[LanPrefix, ...]] | None = None
    link_up: Callable[[str], bool] = lambda link: False
    through: Callable[[str], bool] = lambda link: False
    probes: list[tuple[int, str | None]] = field(default_factory=list)

    def _table(self, table: int, op: str) -> None:
        """Таблица у всех правок одна: первая правка её заводит, другая — отказ `invalid`."""
        if self.table is None:
            self.table = int(table)
        elif self.table != int(table):
            raise _bad_table(op)

    def _route(self, link: str) -> IfName | None:
        return IfName(link) if self.link_up(link) else None

    # ── ответы ──────────────────────────────────────────────────────────────
    def rule_put(self, table: int, mark: int) -> PolicyResult:
        """`route.rule_put`: правило «метка → таблица фичи»."""
        self._table(table, "route.rule_put")
        changed, self.mark = self.mark != int(mark), int(mark)
        return PolicyResult(changed=changed, missed=())

    def active_put(self, table: int, link: str | None) -> PolicyResult:
        """`route.active_put`: маршрут по умолчанию таблицы доступа — в линк несущего слота; `None` — маршрута нет
        (снимать нечего — ничего не пропущено, как у службы хоста)."""
        self._table(table, "route.active_put")
        new = None if link is None else str(link)
        changed, self.active = self.active != new, new
        missed = () if new is None or self.link_up(new) else (PolicyMiss(part="route", slot=None, why="no_link"),)
        return PolicyResult(changed=changed, missed=missed)

    def slot_put(self, table: int, slot: int, link: str, via: str | None) -> PolicyResult:
        """`route.slot_put`: таблица слота с маршрутом в его линк и правило «бит слота → таблица»."""
        self._table(table, "route.slot_put")
        changed = self.slots.get(int(slot)) != str(link)
        self.slots[int(slot)] = str(link)
        missed = () if self.link_up(str(link)) else (
            PolicyMiss(part="slot_route", slot=int(slot), why="no_link"),)
        return PolicyResult(changed=changed, missed=missed)

    def slot_drop(self, table: int, slot: int) -> PolicyResult:
        """`route.slot_drop`: правило слота снято, таблица очищена; слота в образе не было — образ тот же."""
        if self.table is not None and self.table != int(table):
            raise _bad_table("route.slot_drop")
        return PolicyResult(changed=self.slots.pop(int(slot), None) is not None, missed=())

    def clamp_add(self, link: str) -> bool:
        """`route.clamp_add`: подрезка MSS на линке; уже стоит — без изменений."""
        if str(link) in self.clamps:
            return False
        self.clamps.append(str(link))
        return True

    def policy_state(self) -> PolicyState:
        """`route.policy_state`: политика со слов ядра — маршруты в линк, которого в ядре нет, не стоят."""
        return PolicyState(rule=self.mark is not None,
                           route=None if self.active is None else self._route(self.active),
                           slots=tuple(RouteSlot(slot=s, rule=True, route=self._route(link))
                                       for s, link in sorted(self.slots.items())))

    def probe(self, targets: tuple[ProbeTarget, ...], timeout: int, mark: int) -> Probe:
        """`route.probe`: путь по метке — метка доступа в линк таблицы доступа, бит слота — в линк его таблицы;
        прошёл — если путь ведёт в линк и через него проходит трафик."""
        if self.mark is not None and int(mark) == self.mark:
            link = self.active
        else:
            link = next((lk for s, lk in self.slots.items() if int(mark) == 1 << s), None)
        self.probes.append((int(mark), link))
        if link is not None and self.through(link):
            return Probe(ok=True, ms=PROBE_MS)
        return Probe(ok=False, ms=None)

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
    "route.rule_put": "rule_put", "route.active_put": "active_put", "route.slot_drop": "slot_drop",
    "route.clamp_add": "clamp_add", "route.policy_state": "policy_state", "route.probe": "probe",
}

__all__ = ["PROBE_MS", "PolicyHost", "ROUTE_ANSWERS"]
