"""Момент перенесённого решения — не позже момента переноса (agent/reserve/journal/store/moments.py:
`stamp`; store/rebase.py — `now`; зовущие переноса — их часы).

Часы второй стороны спешат: правка её хвоста несёт момент из будущего. Перенос ставит событию держателя
момент события хвоста, но не позже самого переноса — решение не принято позже, чем его перенесли. Иначе
будущий момент закреплялся бы в моментах держателя (живые события, `jrn_moments` после подтверждения), и
настоящие правки по той же колонке, сделанные после переноса, проигрывали бы ему, пока время не догонит.

- хвост из будущего ложится с моментом переноса; правка второй стороны позже переноса (но раньше
  будущего момента) — побеждает, по живому событию и по моменту после подтверждения;
- правка держателя после переноса сохраняется в `jrn_moments` своим моментом, а не будущим, и правка
  второй стороны позже неё побеждает;
- хвост с моментом из прошлого — как прежде, с моментом события хвоста; момент переноса без пояса или не
  разобрался — без предела, как прежде;
- каждый зовущий переноса называет момент переноса своими часами.

Цена ошибки: правка администратора, сделанная позже переноса, тихо проигрывает правке, перенесённой
раньше неё, на расхождение часов сторон; «актуальны на» показывает время из будущего.
"""
from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest

from awgbot.util.rsvjrn import moments
from awgbot.util.rsvjrn.apply import Event
from awgbot.util.rsvjrn.rebase import HOLDER, TAIL
from tests.integration.test_reserve_jrn_rebase import Fork, _basic

pytestmark = [pytest.mark.integration,
              pytest.mark.jrn_raw("моменты событий журнала и захват тест ставит сам, сырым соединением")]

T1 = "2026-11-10T10:00:00.000+00:00"            # решение держателя X
PAST = "2026-11-10T10:30:00.000+00:00"          # правка хвоста из прошлого
MOVE = "2026-11-10T11:00:00.000+00:00"          # момент переноса — часы держателя
AFTER = "2026-11-10T11:02:00.000+00:00"         # правка держателя после переноса
LATER = "2026-11-10T11:05:00.000+00:00"         # правка второй стороны после переноса
FUTURE = "2026-11-10T11:10:00.000+00:00"        # правка хвоста по спешащим часам второй стороны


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


def _name_ats(f: Fork) -> list[str]:
    rows = f.holder._connection().execute("SELECT c, at FROM jrn_events WHERE t = 'clients' AND i > ? ORDER BY i",
                                          (f.holder_from,))
    return [at for c, at in rows if c and '"name"' in c]


def _transfer(f: Fork, at: str):
    """Держатель назвал профиль X в T1, хвост — B в момент `at`; перенос в MOVE."""
    f.holder.update_client_fields(f.seeded["a"], name="X")
    conn = f.holder._connection()
    conn.execute("UPDATE jrn_events SET at = ? WHERE i > ?", (T1, f.holder_from))
    conn.commit()
    f.tail.update_client_fields(f.seeded["a"], name="B")
    rpt = f.holder.jrn_rebase([dataclasses.replace(ev, at=at) for ev in f.events()], now=MOVE)
    assert [(d["col"], d["won"]) for d in rpt.disputed] == [("name", TAIL)], "условие: B выиграл у X"
    return rpt


def _second_tail(f: Fork, old: str, at: str) -> list[Event]:
    """Вторая сторона переименовала профиль `old` → Y в момент `at` и прислала хвостом."""
    return [Event(i=10 ** 6, e=1, t="clients", op="U", k={"id": f.seeded["a"]}, c={"name": "Y"}, o={"name": old},
                  at=at)]


def _name(f: Fork) -> str:
    return f.holder.get_client(f.seeded["a"]).name


def test_a_tail_moment_from_the_future_lies_with_the_moment_of_the_transfer(world):
    f = world()
    _transfer(f, FUTURE)
    assert _name_ats(f) == [T1, MOVE], "перенесённое решение — позже самого переноса"


@pytest.mark.parametrize("acked", [False, True], ids=["live", "acked"])
def test_a_later_edit_of_the_other_side_after_the_transfer_beats_the_future_moment(world, acked):
    f = world()
    _transfer(f, FUTURE)
    if acked:
        f.holder.jrn_acked_set(f.holder.jrn_last_i())
        key = moments.canon({"id": f.seeded["a"]})
        got = f.q("SELECT at FROM jrn_moments WHERE t = 'clients' AND k = ? AND col = 'name'", (key,))
        assert got == [(MOVE,)], f"сохранённый момент — из будущего: {got}"
    rpt = f.holder.jrn_rebase(_second_tail(f, "X", LATER), now=LATER)
    assert _name(f) == "Y" and [d["won"] for d in rpt.disputed] == [TAIL], rpt.disputed


def test_a_holder_edit_after_the_transfer_keeps_its_own_moment(world):
    """Правка держателя после переноса — с моментом позже переноса: подтверждение сохраняет его, а не
    будущий момент перенесённого; правка второй стороны позже неё побеждает."""
    f = world()
    _transfer(f, FUTURE)
    top = f.holder.jrn_last_i()
    f.holder.update_client_fields(f.seeded["a"], name="Z")
    conn = f.holder._connection()
    conn.execute("UPDATE jrn_events SET at = ? WHERE i > ?", (AFTER, top))
    conn.commit()
    f.holder.jrn_acked_set(f.holder.jrn_last_i())
    key = moments.canon({"id": f.seeded["a"]})
    assert f.q("SELECT at FROM jrn_moments WHERE t = 'clients' AND k = ? AND col = 'name'", (key,)) == [(AFTER,)]
    rpt = f.holder.jrn_rebase(_second_tail(f, "X", LATER), now=LATER)
    assert _name(f) == "Y" and [d["won"] for d in rpt.disputed] == [TAIL], rpt.disputed


def test_an_edit_of_the_other_side_before_the_holder_edit_still_loses(world):
    f = world()
    _transfer(f, FUTURE)
    top = f.holder.jrn_last_i()
    f.holder.update_client_fields(f.seeded["a"], name="Z")
    conn = f.holder._connection()
    conn.execute("UPDATE jrn_events SET at = ? WHERE i > ?", (AFTER, top))
    conn.commit()
    rpt = f.holder.jrn_rebase(_second_tail(f, "X", "2026-11-10T11:01:00.000+00:00"), now=LATER)
    assert _name(f) == "Z" and [d["won"] for d in rpt.disputed] == [HOLDER], rpt.disputed


def test_a_tail_moment_from_the_past_is_kept_as_before(world):
    f = world()
    _transfer(f, PAST)
    assert _name_ats(f) == [T1, PAST]


@pytest.mark.parametrize("now", ["2026-11-10T11:00:00.000", "вчера", None], ids=["naive", "garbage", "none"])
def test_a_transfer_moment_without_a_zone_or_unparsed_leaves_the_tail_moment(world, now):
    f = world()
    f.tail.update_client_fields(f.seeded["a"], name="B")
    f.holder.jrn_rebase([dataclasses.replace(ev, at=PAST) for ev in f.events()], now=now)
    assert _name_ats(f) == [PAST]


def test_without_a_named_moment_the_clock_of_this_host_caps_it(world):
    f = world()
    f.tail.update_client_fields(f.seeded["a"], name="B")
    f.holder.jrn_rebase([dataclasses.replace(ev, at="2999-01-01T00:00:00+00:00") for ev in f.events()])
    (at,) = _name_ats(f)
    assert moments._after("2999-01-01T00:00:00+00:00", at) is True, at


def test_every_transfer_caller_names_the_moment_by_its_clock():
    root = Path(__file__).resolve().parents[2] / "awgbot" / "agent"
    calls = []
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "jrn_rebase":
                calls.append((path.name, {kw.arg for kw in node.keywords}))
    assert len(calls) >= 3, calls
    assert all("now" in kws for _name, kws in calls), calls
