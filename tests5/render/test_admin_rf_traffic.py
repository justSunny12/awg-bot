"""Трафик месяца на главной администратора: строка через шлюзы и сбой её учёта (`render/panel/admin.traffic_facts`).

Цена ошибки: трафик через шлюзы пропадает с главной, едва доступ выключили, или сбой учёта выглядит как тишина.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from awgbot.render.clock import Clock
from awgbot.render.panel import admin as words

CLOCK = Clock(tz=timezone.utc, now=datetime(2026, 9, 15, 7, tzinfo=timezone.utc))


def _rows(**kw) -> dict[str, str]:
    return dict(words.traffic_facts(CLOCK, words.Traffic(**{"month": 10, "rf": 0, "rf_on": False, "rf_fault": False, **kw})))


@pytest.mark.parametrize("rf, on, shown", [(0, False, False), (0, True, True), (5, False, True), (5, True, True)])
def test_the_row_stands_while_the_access_is_on_or_the_month_has_its_traffic(rf, on, shown):
    assert any(words.RF_ROW in k for k in _rows(rf=rf, rf_on=on)) is shown


def test_a_fault_of_the_count_is_said_only_beside_the_row():
    assert "учёт не идёт" in _rows(rf_on=True, rf_fault=True)[f"└ {words.RF_ROW}"]
    assert "учёт не идёт" not in "".join(_rows(rf_fault=True).values())


def test_the_month_is_a_door_only_when_there_is_something_behind_it():
    assert "<tg-button" in _rows()["📊 Трафик за сентябрь"]
    assert _rows(month=0)["📊 Трафик за сентябрь"] == "0 ГБ"
