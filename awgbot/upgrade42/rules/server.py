"""server.py — вся база сервера в порядке ссылок между таблицами: люди и устройства, всё, что о них, затем состояние."""
from __future__ import annotations

from typing import Final, Mapping, NamedTuple

from ..move.rows import Rows
from ..source.conf import Conf
from ..source.db import Base
from ..source.state import State
from . import st_routing, st_service, st_slots
from .base import number
from .history import history
from .keys import Around, Fates, Rule, apply
from .keys import rows as state_rows
from .limits import limits
from .net import Window, net
from .people import Owner, people

RULES: Final[Mapping[str, Rule]] = {**st_service.RULES, **st_routing.RULES, **st_slots.RULES}
LEFT: Final = st_service.LEFT | st_routing.LEFT | st_slots.LEFT


class Moved(NamedTuple):
    """Строки и то, о чём скажет отчёт (`people.People`, `keys.Fates`)."""
    rows: tuple[Rows, ...]
    admin_had_profile: bool
    same_code: int
    keys: Fates


def around(base: Base, conf: Conf, window: Window, at: str, feeds: bool, bot: str) -> Around:
    return Around(at=at, slots=frozenset(number("gateways", g, "id") for g in base.rows("gateways", ("id",))),
                  window=bool(window.name), quiet=str(conf.get("updates.poll_schedule")).lower() == "never",
                  sources=st_routing.sources(conf), feeds=feeds, bot=bot)


def keys(state: State, about: Around) -> tuple[tuple[Rows, ...], Fates]:
    """Состояние сервера: записи `st_*` и строки таблиц, которые у 4.2.0 были ключами."""
    fates = Fates()
    rows = (st_routing.slot_rows(state, about, fates), st_routing.source_rows(state, about, fates))
    puts = {(p.table, p.key): p for p in apply(state, "server", RULES, LEFT, about, fates, st_routing.ROWS)}
    puts |= {(p.table, p.key): p for p in (*st_service.made(about), *st_slots.made(about))}
    return (*rows, *state_rows(st_slots.settled(list(puts.values()), fates), about.at)), fates


def server(base: Base, state: State, conf: Conf, owner: Owner, window: Window, at: str, feeds: bool) -> Moved:
    """`feeds` — файл фидов переехал (`rules.files.feeds`). Часть строк читается из базы по ходу записи: `base` открыта, пока их кладут, а закрывается раньше новой (`move.db.NewBase`)."""
    who = people(base, owner, at)
    found, fates = keys(state, around(base, conf, window, at, feeds, owner.bot))
    return Moved((*who.rows, *history(base), *limits(base), *net(base, window, at), *found),
                 who.admin_had_profile, who.same_code, fates)
