"""Integration: удаление профиля оставляет в историях снимки его срока, квоты,
приостановки и отсрочки — те же столбцы, причина удаления, время слоя базы, в
одной транзакции с удалением.

Строки активных таблиц уносит каскад удаления профиля; без снимков аудит
терял бы, каким профиль был в момент удаления. Снимки пишут хранилища модулей
подписок и трафика, удаление — слой базы: сверяются сами строки историй.
"""
from __future__ import annotations

import pytest

from awgbot.infra.db import history

pytestmark = pytest.mark.integration

_AT = "2026-11-12T10:00:00+03:00"
_START = "2026-10-01T00:00:00+03:00"
_END = "2026-11-01T00:00:00+03:00"


@pytest.fixture()
def stamped(db, monkeypatch):
    """База с замершим временем слоя базы: моменты снимков — известные."""
    monkeypatch.setattr(history, "_now_iso", lambda: _AT)
    return db


def _profile(db, *, pause_since: str | None = "2026-10-20T08:00:00+03:00") -> int:
    cid = db.create_client("Alpha", 3, _START, _END, "INV-DUMMY-hist", traffic_limit=5_000, period_kind="month")
    db.update_client_fields(cid, status="active", bonus_bytes=700, bonus_granted_month=1,
                            grace_used=1, grace_pending_cut=3600,
                            pause_active_since=pause_since, pause_reserved_days=7, pause_used_days=2,
                            pause_balance_days=5, pause_mode="user", pause_saved_end="2026-11-08T00:00:00+03:00")
    return cid


def _rows(db, table: str, columns: str, cid: int) -> list[tuple]:
    return [tuple(r) for r in db._connection().execute(
        f"SELECT {columns} FROM {table} WHERE client_id = ? ORDER BY rowid", (cid,))]


_SUB = "period_start, period_end, period_kind, status, archived_at, close_reason"
_QUOTA = "traffic_limit, bonus_bytes, bonus_granted_month, archived_at, close_reason"
_PAUSE = ("pause_active_since, pause_reserved_days, pause_used_days, pause_balance_days, pause_mode, "
          "pause_saved_end, archived_at, close_reason")
_GRACE = "grace_used, grace_pending_cut, archived_at, close_reason"


def test_deleting_a_profile_snapshots_term_quota_pause_and_grace(stamped):
    db = stamped
    cid = _profile(db)
    db.delete_client(cid)
    assert db.get_client(cid) is None
    assert _rows(db, "client_subscription_histories", _SUB, cid) == [
        (_START, _END, "month", "active", _AT, "deleted")]
    assert _rows(db, "client_quota_histories", _QUOTA, cid) == [(5_000, 700, 1, _AT, "deleted")]
    assert _rows(db, "client_pause_histories", _PAUSE, cid) == [
        ("2026-10-20T08:00:00+03:00", 7, 2, 5, "user", "2026-11-08T00:00:00+03:00", _AT, "deleted")]
    assert _rows(db, "client_grace_histories", _GRACE, cid) == [(1, 3600, _AT, "deleted")]


def test_the_reason_given_by_the_caller_goes_into_every_snapshot(stamped):
    db = stamped
    cid = _profile(db)
    db.delete_client(cid, archive_reason="upgraded")
    for table in ("client_subscription_histories", "client_quota_histories", "client_pause_histories",
                  "client_grace_histories"):
        assert _rows(db, table, "close_reason", cid) == [("upgraded",)], table


@pytest.mark.parametrize("since", [None, ""])
def test_no_running_pause_leaves_no_pause_snapshot(stamped, since):
    """Строка приостановки есть (счёт дней), эпизода нет — в историю нечего класть."""
    db = stamped
    cid = _profile(db, pause_since=since)
    db.delete_client(cid)
    assert _rows(db, "client_pause_histories", _PAUSE, cid) == []
    assert len(_rows(db, "client_quota_histories", _QUOTA, cid)) == 1


def test_without_grace_and_pause_rows_only_term_and_quota_are_kept(stamped):
    db = stamped
    cid = db.create_client("Beta", 1, _START, _END, "INV-DUMMY-bare", traffic_limit=0)
    db.delete_client(cid)
    assert _rows(db, "client_subscription_histories", _SUB, cid) == [(_START, _END, None, "active", _AT, "deleted")]
    assert _rows(db, "client_quota_histories", _QUOTA, cid) == [(0, 0, 0, _AT, "deleted")]
    assert _rows(db, "client_pause_histories", _PAUSE, cid) == []
    assert _rows(db, "client_grace_histories", _GRACE, cid) == []


def test_a_technical_rollback_without_reason_writes_no_history(stamped):
    db = stamped
    cid = _profile(db)
    db.delete_client(cid, archive_reason=None)
    assert db.get_client(cid) is None
    for table, cols in (("client_subscription_histories", _SUB), ("client_quota_histories", _QUOTA),
                        ("client_pause_histories", _PAUSE), ("client_grace_histories", _GRACE)):
        assert _rows(db, table, cols, cid) == [], table


def test_snapshots_and_the_delete_share_one_transaction(stamped, monkeypatch):
    """Отказ на последнем снимке откатывает и уже записанные: профиль на месте, историй нет."""
    db = stamped
    cid = _profile(db)

    def boom(*_a, **_k):
        raise RuntimeError("DUMMY-fail")
    monkeypatch.setattr(db, "archive_client_snapshot", boom)
    with pytest.raises(RuntimeError):
        db.delete_client(cid)
    assert db.get_client(cid) is not None
    for table, cols in (("client_subscription_histories", _SUB), ("client_quota_histories", _QUOTA),
                        ("client_pause_histories", _PAUSE), ("client_grace_histories", _GRACE)):
        assert _rows(db, table, cols, cid) == [], table
    assert _rows(db, "client_pause", "pause_active_since", cid) == [("2026-10-20T08:00:00+03:00",)]
    assert _rows(db, "client_grace", "grace_used", cid) == [(1,)]
