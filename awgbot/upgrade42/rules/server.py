"""server.py — все обычные таблицы сервера в порядке ссылок между ними: люди и устройства, затем всё, что о них."""
from __future__ import annotations

from typing import NamedTuple

from ..move.rows import Rows
from ..source.db import Base
from .history import history
from .limits import limits
from .net import Window, net
from .people import Owner, people


class Moved(NamedTuple):
    """Строки и то, о чём скажет отчёт (`people.People`)."""
    rows: tuple[Rows, ...]
    admin_had_profile: bool
    same_code: int


def server(base: Base, owner: Owner, window: Window, at: str) -> Moved:
    """Часть строк читается из базы по ходу записи: `base` открыта, пока их кладут."""
    who = people(base, owner, at)
    return Moved((*who.rows, *history(base), *limits(base), *net(base, window, at)), who.admin_had_profile, who.same_code)
