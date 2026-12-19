"""net.py — сеть: доступ через шлюзы, слоты шлюзов, окно переезда.

Номера слотов — как есть, с разрывами: по ним зовутся линки, подсети и записи состояния. Признака «предпочтительный» у
5.0.0 нет, порядок слотов от него и не зависел.
"""
from __future__ import annotations

from datetime import datetime
from typing import Final, NamedTuple

from ..errors import MoveError
from ..moment import moment
from ..move.rows import Rows, Value
from ..source.db import Base
from .base import number, same

_SLOTS: Final = ("id", "device_id", "link_if", "link_port", "link_cidr", "lan_subnets", "label", "lan_mode", "created_at")


class Window(NamedTuple):
    """Окно переезда профилей из настроек: имя второго интерфейса и три октета его подсети; окна нет — обе пусты."""
    name: str
    prefix: str


def _slots(base: Base) -> list[tuple[Value, ...]]:
    out: list[tuple[Value, ...]] = []
    for row in base.rows("gateways", _SLOTS):
        try:
            row["created_at"] = moment(datetime.fromisoformat(str(row["created_at"])))
        except ValueError:
            raise MoveError("gateways.created_at", "value", f"slot {number('gateways', row, 'id')}") from None
        out.append(tuple(row.values()))
    return out


def _window(window: Window, at: str) -> list[tuple[Value, ...]]:
    """Строка — только второму интерфейсу: основной живёт в настройках, его строку старт 5.0.0 снял бы."""
    if bool(window.name) != bool(window.prefix):
        raise MoveError("app.awg.migration_interface", "value")
    return [(window.name, "moving", window.prefix.rstrip("."), at)] if window.name else []


def net(base: Base, window: Window, at: str) -> tuple[Rows, ...]:
    """`at` — момент переноса: когда доступ разрешили и когда завели окно, 4.2.0 не хранила."""
    return (
        Rows("routing_grant", ("profile_id", "granted_at"),
             [(c["id"], at) for c in base.rows("clients", ("id", "routing_allowed")) if c["routing_allowed"] == 1]),
        # строка — и выключенному: «строки нет» у 5.0.0 значит «устройство новое»
        Rows("routing_device", ("device_id", "is_on"),
             [tuple(d.values()) for d in base.rows("devices", ("id", "routing_on"))]),
        Rows("routing_domain", ("profile_id", "domain", "added_at"),
             (tuple(d.values()) for d in base.rows("client_routing_domains", ("client_id", "domain", "added_at")))),
        Rows("gateways", _SLOTS, _slots(base)),
        Rows("peer_iface", ("name", "role", "subnet_prefix", "defined_at"), _window(window, at)),
        same(base, "migration_cohort"),
    )
