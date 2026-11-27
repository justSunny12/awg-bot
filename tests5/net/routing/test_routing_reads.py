"""Чтения routing из настроек: номер таблицы доступа, срок замера несущего трафик слота без трафика.

Цена ошибки: номер таблицы расходится с настройкой или спрашивает службу хоста; срок замера без трафика
расходится с настройками — несущий трафик слот мерится каждый такт (маячок наружу) или не мерится часами.
"""
from __future__ import annotations

import pytest


# ── таблица доступа ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("settings, want", [({}, 100), ({"app.routing.table": 4321}, 4321)], ids=["default", "set"])
def test_the_table_is_the_own_setting(make, settings, want):
    assert make(settings=settings).rt.table() == want


def test_the_table_does_not_ask_the_host(make):
    w = make(settings={"app.routing.table": 200})
    w.route.journal.clear()
    w.rt.table()
    assert w.route.journal == [], "номер таблицы спрашивал службу хоста"


# ── срок замера без трафика ──────────────────────────────────────────────────

@pytest.mark.parametrize("probe, mult, want", [(30, 10, 300), (45, 4, 180), (60, 0, 0)])
def test_the_idle_probe_is_the_probe_period_times_the_idle_multiplier(make, probe, mult, want):
    w = make(settings={"app.routing.probe_seconds": probe, "app.routing.probe_idle_multiplier": mult})
    got = w.rt.monitor()
    assert got.idle_probe == want, "срок замера несущего трафик без трафика — не период × множитель простоя"
    assert got.probe == probe, "период замера сменился вместе со сроком простоя"

