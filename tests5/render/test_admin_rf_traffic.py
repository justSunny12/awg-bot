"""Строка трафика через шлюзы под трафиком месяца на главной администратора (`render/panel/admin.main_text`):
правило показа — у клиента, агент отдаёт факты (`traffic.rf_shown().enabled`, `traffic.month_total().rf_server`).
Строка есть, когда доступ развёрнут и включён, и когда в месяце такой трафик был, хотя доступ уже выключили; без
того и другого строки нет.

Цена ошибки: администратор не видит трафика через шлюзы за месяц после выключения доступа или видит пустую строку
при доступе, которого нет.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from awgbot.render.clock import Clock
from awgbot.render.panel import admin as words

CLOCK = Clock(tz=timezone.utc, now=datetime(2026, 9, 15, 7, tzinfo=timezone.utc))


def _main(t: words.Traffic) -> str:
    return words.main_text(CLOCK, "test_bot", host="pi", alive=True, uptime=None, metrics=None, rf="up",
                           online=(0, 0), expiring=0, unassigned=0, traffic=t, tail=words.Tail(), at=None)


@pytest.mark.parametrize("rf, on, shown", [(0, False, False), (0, True, True), (5, False, True), (5, True, True)])
def test_the_rf_line_is_shown_when_the_access_is_on_or_the_month_had_such_traffic(rf, on, shown):
    t = words.Traffic(month=10, rf=rf, rf_on=on, rf_fault=False)
    assert (words.rf_traffic_line(t) in _main(t).splitlines()) is shown


def test_a_fault_of_the_accounting_does_not_show_the_line_by_itself():
    """Сбой учёта — хвост строки, а не повод показать её при выключенном доступе без трафика."""
    t = words.Traffic(month=10, rf=0, rf_on=False, rf_fault=True)
    assert words.rf_traffic_line(t) not in _main(t).splitlines()
