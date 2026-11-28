"""«Ядро ждёт переезда» с причиной: второй интерфейс не поднялся.

Цена ошибки: администратор видит отказ без причины или код вместо слов.
"""
from __future__ import annotations

from datetime import timedelta, timezone

import pytest

from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events
from awgbot.render.migration import migration_generation_pending

TZ = timezone(timedelta(hours=3))
CODES = ("no_name", "subnet", "script", "timeout", "unavailable")


def _shown(fields: dict) -> str:
    assert set(fields) <= set(catalog()[ev.evt_migration_needed].resolved("interface_pending").fields)
    tmpl = events.find(ev.evt_migration_needed, "interface_pending", "admin")
    assert tmpl is not None
    return tmpl.marked(fields, TZ)


def test_the_reason_is_required_by_the_catalog():
    got = catalog()[ev.evt_migration_needed].resolved("interface_pending").fields
    assert "why" in got and not str(got["why"]).endswith("?")


@pytest.mark.parametrize("why", CODES)
def test_each_reason_has_its_own_words_and_no_code(why):
    got = _shown({"generation": 2, "applied": 1, "why": why})
    plain = migration_generation_pending()
    assert got != plain and why not in got
    assert got.splitlines()[0] == plain.splitlines()[0] and got.endswith(plain.splitlines()[-1])


def test_the_reasons_read_differently():
    said = {_shown({"why": why}) for why in CODES}
    assert len(said) == len(CODES)


@pytest.mark.parametrize("why", CODES)
def test_the_reason_line_in_the_middle_ends_with_a_period(why):
    assert _shown({"generation": 2, "applied": 1, "why": why}).splitlines()[1].endswith(".")


@pytest.mark.parametrize("why", ["main", "port"])
def test_an_unknown_reason_keeps_the_line_without_the_code(why):
    got = _shown({"why": why})
    assert got != migration_generation_pending() and why not in got
