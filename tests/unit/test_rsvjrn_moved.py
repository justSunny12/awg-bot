"""Метка снимка «журнал гостя перенесён основой» (util/rsvjrn/moved.py): из отметок базы основы — та,
где номер больше; не того вида — нет метки; в части `jrn` снимка — только целые, иначе открытие как
прежде; в метках копии базы (util/rsvpkg/bot.py) поле есть только при отметке.

Цена ошибки: метка из чужой или порченой отметки прячет при открытии правки гостя, которых основа не
переносила; поле в снимке без отметок меняет пакет у всех.
"""
from __future__ import annotations

import json

import pytest

from awgbot.infra.db import Database
from awgbot.util.rsvjrn import moved
from awgbot.util.rsvpkg import bot as pkgbot

pytestmark = pytest.mark.unit


@pytest.fixture()
def db(tmp_path):
    d = Database(str(tmp_path / "bot.db"))
    d.init_schema()
    yield d
    d.close()


def _put(db, key: str, value) -> None:
    db.set_state(key, value if isinstance(value, str) else json.dumps(value))


def test_no_marks_no_field(db):
    assert moved.read(db.get_state) == {}


@pytest.mark.parametrize("done, c9, want", [
    ({"epoch": 3, "e": 2, "F": 12, "upto": 20}, None, {"e": 2, "i": 20}),
    (None, {"e": 2, "F": 16, "upto": 18}, {"e": 2, "i": 18}),
    ({"epoch": 3, "e": 2, "F": 12, "upto": 20}, {"e": 4, "F": 22, "upto": 25}, {"e": 4, "i": 25}),
    ({"epoch": 5, "e": 4, "F": 12, "upto": 30}, {"e": 2, "F": 16, "upto": 18}, {"e": 4, "i": 30}),
])
def test_the_greater_number_of_the_two_marks(db, done, c9, want):
    if done is not None:
        _put(db, "rsv_tail_done", done)
    if c9 is not None:
        _put(db, "rsv_c9", c9)
    assert moved.read(db.get_state) == {moved.FIELD: want}


@pytest.mark.parametrize("raw", [
    {"epoch": 3, "e": 2, "F": 12},                  # отметка прежней версии без номера
    {"e": "2", "upto": 20}, {"e": 2, "upto": True}, {"e": -1, "upto": 20}, {"e": 2, "upto": 0},
    "DUMMY-not-json", "[1, 2]",
])
def test_a_mark_of_another_shape_is_no_mark(db, raw):
    _put(db, "rsv_tail_done", raw)
    assert moved.read(db.get_state) == {}


@pytest.mark.parametrize("marks, want", [
    ({}, None), ({moved.FIELD: None}, None), ({moved.FIELD: [2, 18]}, None),
    ({moved.FIELD: {"e": 2}}, None), ({moved.FIELD: {"e": 2, "i": "18"}}, None),
    ({moved.FIELD: {"e": 2, "i": 18}}, (2, 18)),
])
def test_the_field_of_the_snapshot_is_read_only_whole(marks, want):
    assert moved.parse(marks) == want


def test_the_snapshot_marks_carry_the_field_only_with_a_mark(db, tmp_path):
    path = str(tmp_path / "bot.db")
    _bytes, marks = pkgbot.replica_marked(path)
    assert moved.FIELD not in marks
    _put(db, "rsv_c9", {"e": 2, "F": 16, "upto": 18})
    _bytes, marks = pkgbot.replica_marked(path)
    assert marks[moved.FIELD] == {"e": 2, "i": 18}
