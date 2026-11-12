"""Метка снимка «журнал гостя перенесён основой» (util/rsvjrn/moved.py; util/rsvpkg/bot.py — метки
снимка из копии базы; journal/tail.py — номер перенесённого хвоста в `rsv_tail_done`;
util/rsvjrn/opener.py — открытие по метке).

Основа взяла эпоху после гостя и перенесла его правки своим хвостом — записями его журнала после
«вернуть без резерва» или пришедшим `jtail`; спорные правки гостя проиграли и событий не дали, и номер
её снимка меньше последнего номера гостя. Затем снова авария: на диске резерва — журнал гостя прежней
эпохи. Без метки открытие клало его последнюю правку поверх решения основы, которое уже победило;
по метке:

- записи гостя этой эпохи по отмеченный номер не берутся — они в снимке; база гостя — та же, что у
  основы, и номера на диске не переиспользуются;
- записи после отмеченного — хвост гостя к переносу: первый такт переносит его общим правилом, базы
  сходятся;
- поля нет — открытие как прежде;
- метку дают обе отметки переноса: накопитель «вернуть без резерва» и перенесённый `jtail`.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: после второй аварии проигравшая правка гостя снова главная у гостя и уходит основе его
решением новой эпохи; или правки гостя, которых основа не переносила, пропадают молча.
"""
from __future__ import annotations

import pytest

from awgbot.util.rsvjrn import event, moved, opener
from awgbot.util.rsvjrn.segments import Store
from awgbot.util.rsvpkg import seal
from tests import jrnequiv
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import checked, sends
from tests.integration._reserve_open_layouts import disk, duo, follow, gcreate, names, orphans, rounds
from tests.integration.test_reserve_guest_open_tail import _back, _tick

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _c9_world(duo, deliver: int | None = None) -> tuple[int, int]:
    """Гость открыт, основа следует; гость сделал «Гость1» (основа применила) и дважды переименовал
    Ивана (основе не дошло); основа взяла эпоху («вернуть без резерва») и переименовала Ивана позже;
    гостя нет, резерв отдаёт ей его журнал с диска (`deliver` — сколько записей, None — все); снимок.
    (id Ивана, эпоха гостя)."""
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    follow(duo)
    gcreate(duo, "Гость1")
    rounds(duo)
    with duo.as_guest():
        g_e = int(duo.gdb.jrn_meta()["epoch"])
        duo.gdb.update_client_fields(cid, name="DUMMY-guest-1")
        duo.gdb.update_client_fields(cid, name="DUMMY-guest-2")
        duo.g.guest_jrn_tick()
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY", fork_i=int(duo.a.db.jrn_meta()["applied"]))
    duo.a.reserve_c9_arm(g_e)
    duo.a.db.update_client_fields(cid, name="DUMMY-primary")
    duo.gdb.close()
    duo.gdb, duo.g = None, None
    duo.b.rsv_update("rsv_in", state="idle")
    recs = Store(duo.tmp / "gvar" / "jrn", epoch_cut=True).events(after=int(duo.a.rsv_get("rsv_c9")["upto"]),
                                                                   epoch=g_e)[:deliver]
    got = duo.a.reserve_jrn_in("jev", checked("jev", {"line": duo.line, "e": g_e, "from": event.head(recs[0]).n,
                                                      "n": len(recs), "blob": b"".join(recs).hex()}))
    assert sends(got, "jack"), got
    built = duo.snapshot()
    assert built["jrn"]["i"] < disk(duo)[-1][1], "условие: номер снимка меньше последнего номера гостя"
    return cid, g_e


def _marks(duo) -> dict:
    """Часть `jrn` пакета, который держит резерв."""
    from awgbot.domain.services.reserve.package import guest_pkg_path
    with open(guest_pkg_path(), "rb") as f:
        return seal.open_parts(f.read(), duo.a.reserve_k())["jrn"]


def test_guest_records_already_moved_by_the_primary_are_not_laid_again(duo):
    cid, g_e = _c9_world(duo)
    assert _marks(duo)[moved.FIELD] == {"e": g_e, "i": disk(duo)[-1][1]}, _marks(duo)
    res = duo.open_guest(button=False)
    assert (res.guest_events, res.guest_tail, res.base_tail) == (0, 0, 0), res
    with duo.as_guest():
        assert duo.gdb.get_client(cid).name == duo.a.db.get_client(cid).name, "проигравшая правка гостя — снова главная"
        assert jrnequiv.diff(duo.a.db._connection(), duo.gdb._connection()) == []
        assert duo.gdb.jrn_last_i() >= disk(duo)[-1][1], "номер записи гостя на диске будет выдан снова"


def test_guest_records_after_the_mark_are_its_tail_and_the_bases_converge(duo, monkeypatch):
    cid, g_e = _c9_world(duo, deliver=1)
    mark = _marks(duo)[moved.FIELD]
    assert mark["e"] == g_e and mark["i"] < disk(duo)[-1][1], mark
    res = duo.open_guest(button=False)
    with duo.as_guest():
        tail = duo.gdb.jrn_tail_rows(("open",))
        assert [x.i for x in tail] == [n for e, n in disk(duo) if e == g_e and n > mark["i"]], tail
        assert res.guest_tail == len(tail) and res.guest_events == 0, res
        assert duo.g.rsv_get("rsv_tail").get("open") is True
        assert duo.gdb.get_client(cid).name == duo.a.db.get_client(cid).name
    _tick(duo)
    with duo.as_guest():
        assert duo.gdb.jrn_tail_rows(("wait", "hold", "open")) == [] and orphans(duo.gdb) == []
    _back(duo)
    assert duo.a.db.get_client(cid).name == "DUMMY-primary", "решение основы позже — оно и остаётся"


def test_without_the_field_the_open_is_as_before(duo, monkeypatch):
    """Метки нет (снимок прежней основы) — записи гостя после номера снимка ложатся, как ложились."""
    cid, _g_e = _c9_world(duo)
    marks = {k: v for k, v in _marks(duo).items() if k != moved.FIELD}
    from awgbot.domain.services.reserve.package import guest_pkg_path
    with open(guest_pkg_path(), "rb") as f:
        blob = f.read()
    path = str(duo.tmp / "nomark.db")
    with open(path, "wb") as f:
        seal.open_blob(blob, duo.a.reserve_k()).write_to(f)
    res = opener.build(path, duo.a.reserve_k(), marks, duo.b_keep.path, duo.tmp / "gvar" / "jrn", button=False)
    assert (res.guest_events, res.guest_tail) == (1, 0), res
    import sqlite3
    con = sqlite3.connect(path)
    try:
        name = con.execute("SELECT name FROM clients WHERE id = ?", (cid,)).fetchone()[0]
    finally:
        con.close()
    assert name == "DUMMY-guest-2"


def test_a_tail_moved_by_jtail_marks_the_snapshot(duo):
    """Гость уступил эпоху основе (её `jstale` с точкой) и отдал свой хвост `jtail`: основа перенесла
    его — последний номер перенесённого в её отметке и в метке снимка; после новой аварии хвост гостя
    не ложится второй раз."""
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    gcreate(duo, "Гостевая")
    with duo.as_guest():
        g_e, fork = int(duo.gdb.jrn_meta()["epoch"]), int(duo.gdb.jrn_meta()["acked"])
        duo.gdb.update_client_fields(cid, name="DUMMY-guest-1")
        duo.gdb.update_client_fields(cid, name="DUMMY-guest-2")
        duo.g.guest_jrn_tick()
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY", epoch=g_e + 1, fork_i=fork)
    duo.a.db.update_client_fields(cid, name="DUMMY-primary")
    with duo.as_guest():
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": fork})
        out = duo.g.guest_jrn_tick()
    assert [k for k, _b in out if k == "jtail"], out
    duo.b_to_guest(duo.b_to_a(duo.guest_to_b(out)))
    last = disk(duo)[-1][1]
    done = duo.a.rsv_get("rsv_tail_done")
    assert (done.get("e"), done.get("upto")) == (g_e, last), done
    duo.gdb.close()
    duo.gdb, duo.g = None, None
    duo.b.rsv_update("rsv_in", state="idle")
    built = duo.snapshot()
    assert built["jrn"]["i"] < last, "условие: номер снимка меньше последнего номера гостя"
    assert _marks(duo)[moved.FIELD] == {"e": g_e, "i": last}
    res = duo.open_guest(button=False)
    assert (res.guest_events, res.guest_tail) == (0, 0), res
    with duo.as_guest():
        assert names(duo.gdb).count("Гостевая") == 1 and duo.gdb.get_client(cid).name == "DUMMY-primary"
        assert jrnequiv.diff(duo.a.db._connection(), duo.gdb._connection()) == []
