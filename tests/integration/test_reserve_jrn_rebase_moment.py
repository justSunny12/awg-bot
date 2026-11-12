"""Момент перенесённой правки хвоста (util/rsvjrn/rebase.py, util/rsvjrn/moments.py — stamp): правка
хвоста, которая легла у держателя, становится его событием с моментом самого решения (`at` события
хвоста), а не с моментом переноса.

Раскладка (одна колонка): решение держателя X в T1, правка хвоста B в T0 (позже X), решение второй
стороны Y в T2 (позже B, раньше переноса), перенос в T3 (сейчас). B выигрывает у X; Y, пришедшее
следующим хвостом, выигрывает у B — по живому событию держателя, по моменту, сохранённому после
подтверждения, и у второй стороны, применившей события держателя. Правка второй стороны раньше B
по-прежнему проигрывает: момент B — T0, а не T1 и не момент переноса.

- правка без спора — тоже момент события хвоста; цепочка правок одной колонки — у каждой свой;
- момент хвоста не разобрался или без пояса — событие держателя с моментом переноса, как прежде.

Цена ошибки: более позднее решение администратора второй стороны тихо проигрывает более ранней
правке, перенесённой раньше него; сводка называет более поздней правку, сделанную раньше.
"""
from __future__ import annotations

import dataclasses
import sqlite3

import pytest

from awgbot.common import config
from awgbot.infra.db import Database
from awgbot.util.rsvjrn import moments
from awgbot.util.rsvjrn.apply import Event
from awgbot.util.rsvjrn.rebase import HOLDER, TAIL
from tests.integration.test_reserve_jrn_rebase import Fork, _basic

# моменты событий журнала тест выставляет сам, сырым соединением, и сам включает захват: сторож
# эквивалентности журнала включил бы захват с начала теста, и решения подготовки получили бы момент «сейчас»
pytestmark = [pytest.mark.integration,
              pytest.mark.jrn_raw("моменты событий журнала и захват тест ставит сам, сырым соединением")]

T1 = "2026-11-10T10:00:00.000+00:00"            # решение держателя X
BEFORE_B = "2026-11-10T10:15:00.000+00:00"      # правка второй стороны раньше B
T0 = "2026-11-10T10:30:00.000+00:00"            # правка хвоста B
T2 = "2026-11-10T10:45:00.000+00:00"            # правка второй стороны Y — позже B, раньше переноса


@pytest.fixture()
def world(db, tmp_path):
    made: list[Fork] = []

    def seeded():
        got = _basic(db)
        f = Fork(db, tmp_path)
        f.seeded = got
        made.append(f)
        return f
    yield seeded
    for f in made:
        f.close()


def _first_transfer(f: Fork):
    """Держатель назвал профиль X в T1, хвост — B в T0: B ложится поверх."""
    f.holder.update_client_fields(f.seeded["a"], name="X")
    conn = f.holder._connection()
    conn.execute("UPDATE jrn_events SET at = ? WHERE i > ?", (T1, f.holder_from))
    conn.commit()
    f.tail.update_client_fields(f.seeded["a"], name="B")
    rpt = f.holder.jrn_rebase([dataclasses.replace(ev, at=T0) for ev in f.events()])
    assert [(d["col"], d["won"]) for d in rpt.disputed] == [("name", TAIL)], "условие: B выиграл у X"
    return rpt


def _second_tail(f: Fork, at: str) -> list[Event]:
    """Вторая сторона (держала X) переименовала X → Y в момент `at` и прислала хвостом."""
    return [Event(i=10 ** 6, e=1, t="clients", op="U", k={"id": f.seeded["a"]}, c={"name": "Y"}, o={"name": "X"},
                  at=at)]


def _name(db: Database, cid: int) -> str:
    return db.get_client(cid).name


def _name_ats(f: Fork, db: Database | None = None) -> list[str]:
    conn = (db or f.holder)._connection()
    rows = conn.execute("SELECT c, at FROM jrn_events WHERE t = 'clients' AND i > ? ORDER BY i", (f.holder_from,))
    return [at for c, at in rows if c and '"name"' in c]


# ── перенос ставит момент решения ───────────────────────────────────────────

def test_the_moved_edit_is_a_holder_event_with_the_moment_of_the_tail_event(world):
    f = world()
    _first_transfer(f)
    assert _name_ats(f) == [T1, T0], "перенесённая правка — с моментом переноса, а не решения"


@pytest.mark.parametrize("at, want", [(T2, "Y"), (BEFORE_B, "B")])
def test_a_later_decision_of_the_other_side_beats_the_moved_edit(world, at, want):
    f = world()
    _first_transfer(f)
    rpt = f.holder.jrn_rebase(_second_tail(f, at))
    assert _name(f.holder, f.seeded["a"]) == want
    assert [d["won"] for d in rpt.disputed] == [TAIL if want == "Y" else HOLDER], rpt.disputed


@pytest.mark.parametrize("at, want", [(T2, "Y"), (BEFORE_B, "B")])
def test_the_same_after_the_moved_events_are_acked_and_dropped(world, at, want):
    f = world()
    _first_transfer(f)
    f.holder.jrn_acked_set(f.holder.jrn_last_i())
    assert not _name_ats(f), "условие: подтверждённые события удалены"
    key = moments.canon({"id": f.seeded["a"]})
    got = f.q("SELECT at FROM jrn_moments WHERE t = 'clients' AND k = ? AND col = 'name'", (key,))
    assert got == [(T0,)], f"сохранённый момент — не момент решения: {got}"
    f.holder.jrn_rebase(_second_tail(f, at))
    assert _name(f.holder, f.seeded["a"]) == want


@pytest.mark.parametrize("at, want", [(T2, "Y"), (BEFORE_B, "B")])
def test_the_other_side_learns_the_moment_from_the_applied_events(world, tmp_path, at, want):
    """Вторая сторона применяет события держателя (с их моментами) и сама становится держателем,
    к которому хвост приходит позже."""
    f = world()
    path = str(tmp_path / "second.db")
    dst = sqlite3.connect(path)
    try:
        f.holder._connection().backup(dst)                  # копия на точке расхождения
    finally:
        dst.close()
    old = config.GUEST
    config.GUEST = False
    try:
        second = Database(path)
        second._connection()
    finally:
        config.GUEST = old
    try:
        _first_transfer(f)
        evs = f.holder_events()
        second.jrn_apply(evs)
        assert _name(second, f.seeded["a"]) == "B"
        assert _name_ats(f, second) == [T1, T0], "вторая сторона получила момент переноса"
        conn = second._connection()
        conn.execute("UPDATE jrn_meta SET capture = 1 WHERE id = 1")
        conn.commit()
        second.jrn_rebase(_second_tail(f, at))
        assert _name(second, f.seeded["a"]) == want
    finally:
        second.close()


# ── без спора и цепочка ─────────────────────────────────────────────────────

def test_an_undisputed_edit_carries_its_own_moment(world):
    f = world()
    f.tail.update_client_fields(f.seeded["a"], name="B")
    rpt = f.holder.jrn_rebase([dataclasses.replace(ev, at=T0) for ev in f.events()])
    assert rpt.disputed == [] and rpt.moved == 1
    assert _name_ats(f) == [T0]


def test_a_chain_of_edits_of_one_column_keeps_a_moment_each(world):
    f = world()
    f.tail.update_client_fields(f.seeded["a"], name="B1")
    f.tail.update_client_fields(f.seeded["a"], name="B2")
    ats = [T1, T0]
    f.holder.jrn_rebase([dataclasses.replace(ev, at=ats[n]) for n, ev in enumerate(f.events())])
    assert _name(f.holder, f.seeded["a"]) == "B2"
    assert _name_ats(f) == [T1, T0], "у каждой правки цепочки — свой момент"


@pytest.mark.parametrize("bad", ["вчера", "", "2026-11-10T10:30:00.000"])
def test_a_tail_moment_that_does_not_parse_or_has_no_zone_leaves_the_transfer_moment(world, bad):
    f = world()
    f.tail.update_client_fields(f.seeded["a"], name="B")
    f.holder.jrn_rebase([dataclasses.replace(ev, at=bad) for ev in f.events()])
    (at,) = _name_ats(f)
    got = moments.moment(at)
    assert at != bad and got is not None and got.tzinfo is not None, at
