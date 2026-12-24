"""limits.py — V-12…V-17: блокировки, истории, ограничения и счёт трафика."""
from __future__ import annotations

from collections import Counter
from typing import Final, Iterator

from ..catalog.tables import COLUMNS
from .frame import Diff, Line, Seen, table, whole

# таблицы «как есть» и колонки, которых у 5.0.0 нет
_AS_IS: Final = {"device_traffic": ("missing_count",), "traffic_monthly": (), "server_traffic_monthly": (), "client_quota": (),
                 "client_subscription": (), "client_grace": (), "client_pause": (), "rf_samples": ("last_update",),
                 "migration_cohort": ()}
_HISTORIES: Final = ("client_quota_histories", "client_subscription_histories", "client_grace_histories", "client_pause_histories")


def blocks(s: Seen) -> Iterator[Diff]:
    for was, now, whose in (("clients", "block_profile", "profile_id"), ("devices", "block_device", "device_id")):
        rows = [(r["id"], r["block_reason"]) for r in s.was(was) if r["block_reason"] not in (0, None)]
        have = s.now(now, whose, "reasons")
        if sum(int(r["reasons"] or 0) for r in have) != sum(int(x or 0) for _id, x in rows):
            yield Diff(13, now)
        yield from table(s, 12, now, (whose, "reasons"), rows)


def _added(s: Seen, point: int, name: str, columns: tuple[str, ...], source: str, what: str, kept: bool) -> Iterator[Diff]:
    """История, куда ушла часть снимков `source`: прежние строки — под своими номерами, новые — следом."""
    was = {r["id"]: tuple(r[c] for c in columns) for r in s.was(name)} if kept else {}
    have = {r["id"]: tuple(r[c] for c in columns) for r in s.now(name, "id", *columns)}
    took = tuple(what if c in ("reasons", "block_reason", "traffic_limit") else c for c in columns)
    fresh = Counter(tuple(r[c] for c in took) for r in s.was(source) if r[what] not in (0, None))
    top = max((s.old.sequences().get(name, 0) if kept else 0, *(int(str(n)) for n in was)))
    new = {n: row for n, row in have.items() if n not in was}
    if any(have.get(n) != row for n, row in was.items()) or Counter(new.values()) != fresh or any(int(str(n)) <= top for n in new):
        yield Diff(point, name)


def histories(s: Seen) -> Iterator[Diff]:
    yield from _added(s, 14, "client_block_histories", ("client_id", "block_reason", "archived_at", "close_reason"),
                      "clients_histories", "block_reason", True)
    yield from _added(s, 14, "device_block_histories", ("device_id", "client_id", "reasons", "archived_at", "close_reason"),
                      "devices_histories", "block_reason", False)
    yield from _added(s, 14, "device_quota_histories", ("device_id", "client_id", "traffic_limit", "archived_at", "close_reason"),
                      "devices_histories", "traffic_limit", True)
    for name in _HISTORIES:
        yield from whole(s, 15, name)
    yield from whole(s, 15, "devices_histories", "block_reason", "traffic_limit")
    for name, account, gone in (("clients_histories", "tg_id", "block_reason"), ("device_friend_histories", "friend_tg_id", "friend_code")):
        columns = tuple(c for c in COLUMNS[name] if c not in (account, gone))
        want: list[Line] = [(*(r[c] for c in columns), None if r[account] is None else f"telegram:{str(r[account])}") for r in s.was(name)]
        yield from table(s, 15, name, (*columns, "who"), want)


def traffic(s: Seen) -> Iterator[Diff]:
    for name, dropped in _AS_IS.items():
        yield from whole(s, 16, name, *dropped)
    keys = {d["id"]: d["public_key"] for d in s.was("devices")}
    samples = ("device_id", "last_rx", "last_tx")          # момента смены базы у 5.0.0 нет
    yield from table(s, 16, "traffic_samples", samples, (tuple(r[c] for c in samples) for r in s.was("traffic_samples")))
    yield from table(s, 17, "traffic_samples", ("device_id", "public_key"),
                     ((r["device_id"], keys.get(r["device_id"])) for r in s.was("traffic_samples")))
