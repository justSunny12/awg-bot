"""Хвост из открытия у гостя, уступившего эпоху до первого такта (journal/guestj_tail.py:
_tail_mark_get, _tail_mark_put; journal/guestj.py: такт; journal/tail.py: reserve_tail_finalize).

Открытие отложило хвостом записи гостя прежней эпохи; до первого такта журнала основа взяла эпоху
выше, и гость уступил (её `jstale` с точкой или проба кворума). Хвост из открытия основе не шлётся
никогда — её точка не точка хвоста, и она его не примет: он ждёт, как отложенный, а переносит его сам
гость, когда снова держатель, — возврат права записи администратором резерва. Правки гостя после
открытия, ставшие при уступке его хвостом, лежат рядом под своим состоянием и своей отметкой (запись
уступки не вытесняет записей хвоста из открытия) и уходят основе по её точке, как обычный хвост
уступки; отметка хвоста из открытия переживает и подготовку, и снятие хвоста уступки. После
возвращения основы базы сходятся.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: гость шлёт основе хвост, который она отвергает, — возврат ждёт его до срока, а правки
гостя теряются; или хвост из открытия уходит основе вместе с новым и не встаёт ни там, ни здесь.
"""
from __future__ import annotations

import pytest

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo, gcreate, names, orphans, reopen, to_keep
from tests.integration.test_reserve_guest_open_tail import _back, _served
from tests.integration.test_reserve_guest_rearm_numbers import _rearm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _opened_with_tail(duo, *guest: str) -> int:
    """Гость сделал правки, основа взяла эпоху и сделала «Пётр», её события у резерва; гость уступил по её
    `jstale`; резерв перезагрузился — открытие с хвостом гостя. Эпоха, открытая гостем."""
    g_e, fork = _served(duo, *guest)
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.edit("Пётр")
    with duo.as_guest():
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": fork})
    duo.b_to_guest(to_keep(duo, fork, g_e + 1))
    duo.a.db.jrn_acked_set(duo.a.db.jrn_last_i())                 # резерв их подтвердил
    res = reopen(duo)
    assert res.guest_tail, f"условие: открытие с хвостом гостя: {res}"
    with duo.as_guest():
        assert duo.g.rsv_get("rsv_tail").get("open") is True
    return res.epoch


def _yield(duo, how: str, opened_e: int) -> None:
    """Основа берёт эпоху выше открытой гостем; гость уступает до первого такта."""
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=opened_e + 1)
    with duo.as_guest():
        if how == "jstale":
            duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": opened_e + 1,
                                          "F": int(duo.a.db.jrn_meta()["fork_i"])})
        else:
            duo.g.reserve_quorum_adopt(opened_e + 1, "DUMMY-voter")
        assert duo.gdb.jrn_meta()["holder"] == "peer", "условие: гость уступил"


def _silent(duo, ticks: int = 3) -> None:
    """Такты гостя: хвост основе не уходит, ждёт целиком с отметкой «из открытия»."""
    with duo.as_guest():
        before = [x.i for x in duo.gdb.jrn_tail_rows(("wait", "hold", "open"))]
        for _ in range(ticks):
            duo.clock.advance(61)
            out = duo.g.guest_jrn_tick()
            assert not [k for k, _b in out if k == "jtail"], out
        assert [x.i for x in duo.gdb.jrn_tail_rows(("wait", "hold", "open"))] == before
        assert duo.g.rsv_get("rsv_tail").get("open") is True


def _rearmed_and_converged(duo, *guest: str) -> None:
    with duo.as_guest():
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
    _rearm(duo)
    with duo.as_guest():
        assert duo.gdb.jrn_tail_rows(("wait", "hold", "open")) == [] and duo.g.rsv_get("rsv_tail") == {}
        got = names(duo.gdb)
        assert all(got.count(n) == 1 for n in guest) and orphans(duo.gdb) == [], got
    _back(duo)
    got = names(duo.a.db)
    assert all(got.count(n) == 1 for n in guest + ("Пётр",)), got


@pytest.mark.parametrize("how", ["jstale", "probe"])
def test_the_open_tail_waits_after_a_yield_and_the_rearm_moves_it(duo, how):
    opened = _opened_with_tail(duo, "Гостевая", "Гостевая2")
    _yield(duo, how, opened)
    _silent(duo)
    _rearmed_and_converged(duo, "Гостевая", "Гостевая2")


def test_a_new_tail_beside_the_open_tail_goes_to_the_primary_by_its_point(duo):
    """Правка гостя после открытия до первого такта (событие его эпохи, основе не дошло) при уступке с
    точкой основы стала его хвостом уступки: он лежит рядом с хвостом из открытия под своей отметкой и
    уходит основе по её точке; хвост из открытия основе не идёт и ждёт целиком, его переносит возврат
    права записи."""
    opened = _opened_with_tail(duo, "Гостевая")
    with duo.as_guest():
        f_open = int(duo.g.rsv_get("rsv_tail")["F"])
        open_tail = [x.i for x in duo.gdb.jrn_tail_rows(("open",))]
    gcreate(duo, "Поздняя")
    with duo.as_guest():
        mine = [x.i for x in duo.gdb.jrn_events_after(0, 1000, epoch=opened)]
        assert mine and not set(mine) & set(open_tail), f"условие: номера не пересекаются: {mine} {open_tail}"
    _yield(duo, "jstale", opened)
    fork = int(duo.a.db.jrn_meta()["fork_i"])
    with duo.as_guest():
        mark = duo.g.rsv_get("rsv_tail")
        assert mark.get("open") is True and int(mark["F"]) == f_open, mark
        assert [x.i for x in duo.gdb.jrn_tail_rows(("open",))] == open_tail
        assert [x.i for x in duo.gdb.jrn_tail_rows()] == mine
        assert "Поздняя" not in names(duo.gdb), "правка уступки не откачена"
        out = duo.g.guest_jrn_tick()
    jtail = [b for k, b in out if k == "jtail"]
    assert jtail and all(b["F"] == fork for b in jtail), f"хвост уступки основе не ушёл по её точке: {out}"
    duo.b_to_guest(duo.a_to_b(duo.b_to_a(duo.guest_to_b(out))))
    got = names(duo.a.db)
    assert got.count("Поздняя") == 1 and "Гостевая" not in got, got
    with duo.as_guest():
        assert duo.gdb.jrn_tail_rows() == [] and [x.i for x in duo.gdb.jrn_tail_rows(("open",))] == open_tail
        mark = duo.g.rsv_get("rsv_tail")
        assert mark.get("open") is True and int(mark["F"]) == f_open and not mark.get("y"), mark
    _silent(duo)
    with duo.as_guest():
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
    _rearm(duo)
    with duo.as_guest():
        assert duo.gdb.jrn_tail_rows(("wait", "hold", "open")) == [] and duo.g.rsv_get("rsv_tail") == {}
        assert names(duo.gdb).count("Гостевая") == 1 and orphans(duo.gdb) == [], names(duo.gdb)
    _back(duo)
    for db in (duo.a.db, duo.gdb):
        got = names(db)
        assert all(got.count(n) == 1 for n in ("Гостевая", "Поздняя", "Пётр")) and orphans(db) == [], got
