"""Метка снимка «журнал гостя перенесён» живёт, пока журнал гостя лежит на диске резерва
(journal/gjdisk.py — постоянная метка `rsv_gj_moved` и её снятие по слову резерва; journal/c9.py,
tail.py — запись метки той же транзакцией, что перенос; util/rsvjrn/moved.py — метка снимка).

Перенос правок гостя основой («вернуть без резерва», пришедший `jtail`) кончается снятием своей
отметки, а журнал гостя на диске резерва ещё лежит. Метка снимка берётся из постоянной метки основы:

- перенос завершён, журнал на диске резерва ещё лежит — снимок с меткой, открытие не кладёт
  перенесённое второй раз;
- резерв сказал, что журнала гостя этой эпохи на его диске нет (или там журнал другой эпохи), — метка
  снята, снимок без неё; пока резерв несёт гостя или говорит о журнале той же эпохи — метка стоит.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: после второй аварии проигравшая правка гостя снова главная у гостя и уходит основе его
решением; или метка, не снятая никогда, прячет записи журнала новой линии той же эпохи.
"""
from __future__ import annotations

import pytest

from awgbot.util.rsvjrn import moved
from tests import jrnequiv
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import checked
from tests.integration._reserve_open_layouts import disk, duo
from tests.integration.test_reserve_jrn_moved_mark import _c9_world, _marks

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _c9_done(duo) -> tuple[int, int, int]:
    """Правки гостя перенесены «вернуть без резерва» целиком, основа дома без рычага, резерв сказал
    «журнала после перенесённого нет» — отметка переноса снята, журнал гостя на диске остался.
    (id Ивана, эпоха гостя, последний номер на диске)."""
    cid, g_e = _c9_world(duo)
    duo.a.rsv_update("rsv_out", state="home", step="", await_merge=False)
    upto = int(duo.a.rsv_get("rsv_c9")["upto"])
    duo.a.reserve_jrn_in("jc9none", checked("jc9none", {"line": duo.line, "e": g_e, "last": upto}))
    assert duo.a.rsv_get("rsv_c9") == {}, "условие: отметка переноса снята"
    last = disk(duo)[-1][1]
    assert upto == last, "условие: перенесено всё, что на диске"
    return cid, g_e, last


def _st(duo, **over) -> None:
    """`st` резерва основе (его взгляд на линию основы с журналом гостя на диске)."""
    duo.st_b(**{"in": "idle", **over})


def test_the_mark_outlives_the_finished_move_while_the_journal_is_on_the_reserve_disk(duo):
    cid, g_e, last = _c9_done(duo)
    assert duo.a.rsv_get("rsv_gj_moved") == {"e": g_e, "upto": last}
    _st(duo)                                                       # резерв: журнал той же эпохи на диске
    duo.snapshot()
    assert _marks(duo)[moved.FIELD] == {"e": g_e, "i": last}, _marks(duo)
    res = duo.open_guest(button=False)
    assert (res.guest_events, res.guest_tail) == (0, 0), res
    with duo.as_guest():
        assert duo.gdb.get_client(cid).name == duo.a.db.get_client(cid).name, "перенесённое легло второй раз"
        assert jrnequiv.diff(duo.a.db._connection(), duo.gdb._connection()) == []


def test_the_reserve_saying_there_is_no_guest_journal_drops_the_mark(duo):
    _cid, _g_e, _last = _c9_done(duo)
    duo.b.guest_jrn_store().wipe()
    _st(duo)
    assert duo.a.rsv_get("rsv_gj_moved") == {}
    duo.snapshot()
    assert moved.FIELD not in _marks(duo), _marks(duo)


def test_a_guest_journal_of_another_epoch_drops_the_mark(duo):
    _cid, g_e, last = _c9_done(duo)
    duo.b.__dict__.pop("_keep_gj_cache", None)
    duo.mp.setattr(duo.b, "_keep_guest_disk", lambda line: {"gj_e": g_e + 2, "gj_last": last + 5})
    _st(duo)
    assert duo.a.rsv_get("rsv_gj_moved") == {}


@pytest.mark.parametrize("why", ["hosting", "no_keep", "other_line"])
def test_the_mark_stays_while_the_reserve_says_nothing_about_the_disk(duo, why):
    _cid, g_e, last = _c9_done(duo)
    duo.b.guest_jrn_store().wipe()
    if why == "hosting":                                           # гость поднят — о диске резерв молчит
        duo.b.rsv_update("rsv_in", state="serving", kind="dead")
        _st(duo, **{"in": "serving"})
    elif why == "no_keep":
        rm.st_in(duo.a, caps=list(duo.b_caps), **{"in": "idle"})
    else:
        keep = duo.b.reserve_keep_view()
        rm.st_in(duo.a, caps=list(duo.b_caps), jrn={"keep": {**keep, "line": "DUMMY-other-line"}}, **{"in": "idle"})
    assert duo.a.rsv_get("rsv_gj_moved") == {"e": g_e, "upto": last}


def test_a_tail_moved_by_jtail_writes_the_mark_too(duo):
    """Хвост гостя пришёл `jtail` и перенесён основой — и постоянная метка той же транзакцией."""
    from tests.integration._reserve_open_layouts import gcreate
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    gcreate(duo, "Гостевая")
    with duo.as_guest():
        g_e, fork = int(duo.gdb.jrn_meta()["epoch"]), int(duo.gdb.jrn_meta()["acked"])
        duo.g.guest_jrn_tick()
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY", epoch=g_e + 1, fork_i=fork)
    with duo.as_guest():
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": fork})
        out = duo.g.guest_jrn_tick()
    duo.b_to_guest(duo.b_to_a(duo.guest_to_b(out)))
    done = duo.a.rsv_get("rsv_tail_done")
    assert done.get("upto") and duo.a.rsv_get("rsv_gj_moved") == {"e": g_e, "upto": int(done["upto"])}
