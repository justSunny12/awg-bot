"""gateway.py — вся база шлюза: участник установки и состояние.

Людей на шлюзе нет (`check.unknown` отказал бы), а бота и администратора Telegram у шлюза 5.0.0 нет: им управляют из бота
сервера и из терминала. Поэтому участник один — терминал хоста; привязку чата назначит документ сервера.
"""
from __future__ import annotations

from typing import Final, Mapping, NamedTuple

from ..move.rows import Rows
from ..source.interfaces import Gateway
from ..source.state import State
from . import gw_mon, gw_state
from .keys import Around, Fates, Rule, apply
from .keys import rows as state_rows

RULES: Final[Mapping[str, Rule]] = gw_state.RULES
LEFT: Final = gw_state.LEFT
WHOLE: Final = frozenset((*gw_state.SERVER, *gw_mon.FORMS))    # складываются в одну запись по нескольку ключей


class Moved(NamedTuple):
    """Строки и то, о чём скажет отчёт."""
    rows: tuple[Rows, ...]
    keys: Fates


def around(host: Gateway, at: str) -> Around:
    return Around(at=at, linked=host.link is not None and bool(host.link.peers))


def _owner(at: str) -> tuple[Rows, ...]:
    return (Rows("participants", ("id", "name", "created_at"), [(1, "", at)]),
            Rows("identities", ("participant_id", "provider", "subject", "created_at"), [(1, "cli", "root", at)]),
            Rows("participant_roles", ("participant_id", "role"), [(1, "admin")]))


def gateway(state: State, about: Around) -> Moved:
    fates = Fates()
    puts = [*apply(state, "gateway", RULES, LEFT, about, fates, WHOLE), *gw_state.server(state, fates),
            *gw_mon.series(state, fates), *gw_state.made(about)]
    return Moved((*_owner(about.at), *state_rows(list({(p.table, p.key): p for p in puts}.values()), about.at)), fates)
