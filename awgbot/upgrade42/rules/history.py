"""history.py — истории: снимки снятых профилей и устройств, их блокировок, квот и передач.

4.2.0 хранила в снимке профиля и устройства и причины блокировки, и предел трафика; у 5.0.0 это истории своих
владельцев. Такие части снимка уходят в них новыми строками — после перенесённых, чтобы ни один прежний номер не
сменил смысла. Чей был снимок — словом привязки; текст кода приглашения в историю не переносится.
"""
from __future__ import annotations

from typing import Final, Iterator

from ..catalog.tables import COLUMNS
from ..move.rows import Rows, Value
from ..source.db import Base
from .base import number, same

_SAME: Final = ("client_block_histories", "client_quota_histories", "device_quota_histories",
                "client_subscription_histories", "client_grace_histories", "client_pause_histories")


def _whose(base: Base, table: str, account: str, without: tuple[str, ...]) -> Rows:
    """История, где номер Telegram становится привязкой словом."""
    columns = tuple(c for c in COLUMNS[table] if c != account and c not in without)

    def values() -> Iterator[tuple[Value, ...]]:
        for row in base.rows(table, (*columns, account)):
            who = None if row[account] is None else f"telegram:{number(table, row, account)}"
            yield (*(row[c] for c in columns), who)
    return Rows(table, (*columns, "who"), values(), base.sequences().get(table, 0))


def _split(base: Base, source: str, what: str, table: str, column: str) -> Rows:
    """Часть снимка `what` — своей строкой истории `table`; пустая и нулевая — строки нет."""
    about = tuple(c for c in ("device_id", "client_id") if c in COLUMNS[source]) + ("archived_at", "close_reason")
    return Rows(table, (*about, column), (tuple(row.values()) for row in base.rows(source, (*about, what)) if row[what]))


def history(base: Base) -> tuple[Rows, ...]:
    return (
        *(same(base, table) for table in _SAME),
        _whose(base, "clients_histories", "tg_id", ("block_reason",)),
        same(base, "devices_histories", without=("block_reason", "traffic_limit")),
        _whose(base, "device_friend_histories", "friend_tg_id", ("friend_code",)),
        _split(base, "clients_histories", "block_reason", "client_block_histories", "block_reason"),
        _split(base, "devices_histories", "block_reason", "device_block_histories", "reasons"),
        _split(base, "devices_histories", "traffic_limit", "device_quota_histories", "traffic_limit"),
    )
