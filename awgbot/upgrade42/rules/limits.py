"""limits.py — чем ограничены профиль и устройство: причины блокировки, подписка, квота, счётчики трафика."""
from __future__ import annotations

from typing import Final

from ..move.rows import Rows
from ..source.db import Base
from .base import same

_SAME: Final = ("client_subscription", "client_quota", "client_grace", "client_pause", "traffic_monthly",
                "server_traffic_monthly")


def _blocked(base: Base, source: str, table: str, column: str) -> Rows:
    return Rows(table, (column, "reasons"), [(row["id"], row["block_reason"])
                                             for row in base.rows(source, ("id", "block_reason")) if row["block_reason"]])


def limits(base: Base) -> tuple[Rows, ...]:
    keys = {d["id"]: d["public_key"] for d in base.rows("devices", ("id", "public_key"))}
    # момента последней смены базы опроса (`last_update`) 5.0.0 не хранит: дельту считают по самим счётчикам
    samples = ("device_id", "last_rx", "last_tx")
    return (
        _blocked(base, "clients", "block_profile", "profile_id"),
        _blocked(base, "devices", "block_device", "device_id"),
        *(same(base, table) for table in _SAME),
        same(base, "device_traffic", without=("missing_count",)),
        same(base, "rf_samples", without=("last_update",)),
        # замер — чей он: по ключу 5.0.0 узнаёт, что счётчик пира начат заново
        Rows("traffic_samples", (*samples, "public_key"),
             [(*row.values(), keys.get(row["device_id"])) for row in base.rows("traffic_samples", samples)]),
    )
