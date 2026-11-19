"""Месячный итог трафика через второй сервер (`reserve/pair/store`: `month_put`, `months`, `month`).

Цена ошибки: повтор закрытия месяца, дописавший вторую строку, удваивает итог на экране и в копии; закрытие,
легшее мимо отката транзакции переезда, оставляет итог месяца, которого автомат не закрывал; неверный порядок или
лишние строки в ресурсе экрана — администратор видит не последние месяцы.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.pair.store.model import MonthRow
from tests5.reserve.pair_store import _make as M


@pytest.fixture
def rig(tmp_path) -> M.Rig:
    return M.make(tmp_path)


def test_a_closed_month_reads_back_with_its_direction(rig):
    rig.store.month_put(None, "2026-01", "out", 1500, 2500)
    row = rig.store.month("2026-01", "out")
    assert isinstance(row, MonthRow)
    assert (row.month, row.dir, row.rx, row.tx) == ("2026-01", "out", 1500, 2500)
    assert row.at, "момент закрытия не записан"
    assert rig.store.month("2026-01", "in") is None, "итог другого направления появился сам"
    assert rig.store.month("2025-12", "out") is None


def test_closing_the_same_month_again_replaces_the_row(rig):
    rig.store.month_put(None, "2026-01", "out", 1, 2)
    rig.store.month_put(None, "2026-01", "out", 10, 20)
    row = rig.store.month("2026-01", "out")
    assert row is not None and (row.rx, row.tx) == (10, 20), "повтор не заменил итог"
    assert [(r.month, r.dir) for r in rig.store.months()] == [("2026-01", "out")], "повтор дописал вторую строку"


def test_month_put_in_the_callers_transaction_lands_only_with_its_commit(rig):
    rig.rolled_back(lambda cur: rig.store.month_put(cur, "2026-01", "in", 5, 6))
    assert rig.store.month("2026-01", "in") is None, "откат транзакции вызывающего оставил итог месяца"
    rig.committed(lambda cur: rig.store.month_put(cur, "2026-01", "in", 5, 6))
    row = rig.store.month("2026-01", "in")
    assert row is not None and (row.rx, row.tx) == (5, 6)


def test_a_rolled_back_repeat_keeps_the_previous_total(rig):
    rig.store.month_put(None, "2026-01", "in", 5, 6)
    rig.rolled_back(lambda cur: rig.store.month_put(cur, "2026-01", "in", 50, 60))
    row = rig.store.month("2026-01", "in")
    assert row is not None and (row.rx, row.tx) == (5, 6), "откатанный повтор заменил итог"


def test_months_come_newest_first_and_both_directions_of_a_month_together(rig):
    for month, d in [("2025-11", "out"), ("2026-01", "in"), ("2025-12", "in"), ("2026-01", "out"),
                     ("2025-12", "out")]:
        rig.store.month_put(None, month, d, 1, 1)
    rows = rig.store.months()
    assert [r.month for r in rows] == ["2026-01", "2026-01", "2025-12", "2025-12", "2025-11"], \
        f"месяцы не от новых к старым: {[(r.month, r.dir) for r in rows]}"
    assert [r.dir for r in rows[:4]] == ["in", "out", "in", "out"], "внутри месяца направления не по имени"


@pytest.mark.parametrize("limit, want", [(12, 12), (3, 3), (20, 14)])
def test_months_gives_no_more_than_the_limit_and_keeps_the_newest(rig, limit, want):
    """Таблица хранит все закрытые месяцы; ресурс экрана берёт не больше `limit` новых."""
    months = [f"{2025 + (i // 12)}-{i % 12 + 1:02d}" for i in range(14)]     # 2025-01 … 2026-02
    for m in months:
        rig.store.month_put(None, m, "out", 1, 1)
    rows = rig.store.months(limit)
    assert [r.month for r in rows] == sorted(months, reverse=True)[:want], f"limit={limit}: не те месяцы"


def test_months_without_any_totals_is_empty(rig):
    assert rig.store.months() == ()
