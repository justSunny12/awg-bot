"""Счёт переезда: строка главной и слова готовности — люди и их устройства, шлюзы — хвостом «🛰», только если шлюзы
были в составе.

Цена ошибки: шлюз считается устройством человека («1 из 3 устройств» при двух телефонах); готовность молчит о
шлюзе, которого ждала; при составе без шлюзов строка и слова меняются; состав из одного шлюза — «0 из 0 профилей».
"""
from __future__ import annotations

from datetime import timedelta, timezone

from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events
from awgbot.render.migration import migration_ready
from awgbot.render.panel.admin import migration_counts, migration_line

TZ = timezone(timedelta(hours=3))
GW = "🛰"


def test_the_gateways_are_a_tail_after_the_people():
    people = migration_counts((1, 2, 1, 2, 0, 0))
    got = migration_counts((1, 2, 1, 2, 0, 1))
    assert got.startswith(people + " · ") and got.endswith(f"{GW} 0 из 1")


def test_without_gateways_in_the_composition_there_is_no_tail():
    assert GW not in migration_counts((1, 2, 1, 2, 0, 0))


def test_a_composition_of_only_gateways_shows_only_the_tail():
    assert migration_counts((0, 0, 0, 0, 0, 1)) == f"{GW} 0 из 1"
    assert migration_line((0, 0, 0, 0, 0, 1), "alpha_bot") != ""


def test_an_empty_composition_has_no_line():
    assert migration_line((0, 0, 0, 0, 0, 0), "alpha_bot") == ""
    assert migration_line(None, "alpha_bot") == ""


def _ready(fields: dict) -> str:
    assert set(fields) <= set(catalog()[ev.evt_migration_ready].resolved("").fields)
    tmpl = events.find(ev.evt_migration_ready, "", "admin")
    assert tmpl is not None
    return tmpl.marked(fields, TZ)


def test_the_catalog_carries_the_gateways_of_the_readiness():
    got = catalog()[ev.evt_migration_ready].resolved("").fields
    assert got.get("gateways_done") == "int" and got.get("gateways_total") == "int"


def test_the_readiness_names_the_gateways_it_waited_for():
    base = {"profiles_done": 2, "profiles_total": 2, "devices_done": 2, "devices_total": 2}
    without = _ready({**base, "gateways_done": 0, "gateways_total": 0})
    got = _ready({**base, "gateways_done": 1, "gateways_total": 1})
    assert GW not in without and without == migration_ready(2, 2, 2, 2, 0, 0)
    assert f"{GW} 1 из 1" in got
    assert got.splitlines()[0] == without.splitlines()[0] and got.splitlines()[-1] == without.splitlines()[-1]


def test_the_readiness_of_a_composition_of_only_gateways_has_no_zeros_of_people():
    got = _ready({"profiles_done": 0, "profiles_total": 0, "devices_done": 0, "devices_total": 0,
                  "gateways_done": 1, "gateways_total": 1})
    assert got == migration_ready(0, 0, 0, 0, 1, 1)
    assert "0 из 0" not in got and f"{GW} 1 из 1" in got.splitlines()
