"""Метка «журнал гостя перенесён» при двух эпизодах (util/rsvjrn/moved.py: выбор отметки;
agent/reserve/journal/gjdisk.py: постоянная метка `rsv_gj_moved`).

Отметка перенесённого `jtail` (`rsv_tail_done`) не снимается никогда, и у прошлого эпизода номер бывает
больше нынешнего. На диске резерва может лежать журнал гостя последнего эпизода — метка снимка о нём:
та, где эпоха больше, а при равной — номер; постоянная метка новым эпизодом заменяется, прошлым — нет.

Цена ошибки: снимок несёт метку прошлого эпизода, открытие не отсекает уже перенесённые записи
нынешнего — они ложатся второй раз.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.reserve.journal import gjdisk
from awgbot.infra.db import Database
from awgbot.util.rsvjrn import moved

pytestmark = pytest.mark.unit


@pytest.fixture()
def db(tmp_path):
    d = Database(str(tmp_path / "bot.db"))
    d.init_schema()
    yield d
    d.close()


def _put(db, e: int, upto: int) -> None:
    conn = db._connection()
    gjdisk.moved_put(conn, e, upto)
    conn.commit()


@pytest.mark.parametrize("key", ["rsv_c9", "rsv_gj_moved"])
def test_a_past_episode_with_a_greater_number_does_not_shadow_the_current_one(db, key):
    db.set_state("rsv_tail_done", json.dumps({"epoch": 7, "e": 6, "F": 150, "upto": 200}))
    db.set_state(key, json.dumps({"e": 9, "F": 40, "upto": 50}))
    assert moved.read(db.get_state) == {moved.FIELD: {"e": 9, "i": 50}}


def test_the_same_epoch_takes_the_greater_number(db):
    db.set_state("rsv_tail_done", json.dumps({"epoch": 10, "e": 9, "F": 40, "upto": 45}))
    db.set_state("rsv_gj_moved", json.dumps({"e": 9, "upto": 50}))
    assert moved.read(db.get_state) == {moved.FIELD: {"e": 9, "i": 50}}


def test_the_lasting_mark_follows_the_newer_episode_only(db):
    _put(db, 6, 200)
    assert json.loads(db.get_state("rsv_gj_moved")) == {"e": 6, "upto": 200}
    _put(db, 9, 50)
    assert json.loads(db.get_state("rsv_gj_moved")) == {"e": 9, "upto": 50}, "новый эпизод не заменил прошлый"
    _put(db, 6, 300)
    _put(db, 9, 40)
    assert json.loads(db.get_state("rsv_gj_moved")) == {"e": 9, "upto": 50}, "прошлый эпизод или меньший номер"
    _put(db, 9, 60)
    assert json.loads(db.get_state("rsv_gj_moved")) == {"e": 9, "upto": 60}
