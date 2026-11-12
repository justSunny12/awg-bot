"""Досылка истории линии после следования (journal/ship.py: _jrn_events_out, _jrn_need_in, _jrn_has;
journal/keep.py: _keep_jev_in).

Основа следовала за гостем (применила его события — они лежат у неё с их номерами и эпохой гостя),
затем взяла эпоху и пишет свои. Резерв хранит её линию по номер до следования:

- основа шлёт события линии подряд, какой бы эпохи они ни были, — применённые события гостя и затем
  свои; резерв принимает их подряд, эпохи в хранилище идут по возрастанию номеров; досылки по кругу
  нет; открытие по такому хранилищу собирает базу основы;
- сообщение несёт эпоху основы, записи — свою: записи выше эпохи сообщения или двух эпох — отказ;
  записи ниже эпохи, которую резерв уже хранит, — просьба снимка;
- нужных событий у основы нет (сняты подтверждением или ушли хвостом) — снимок, строкой журнала один
  раз на эпизод.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: события основы после следования не встают у резерва до ближайшего снимка (просьба
досылки каждый такт), а авария в это окно поднимает пользователей без её решений; или хранилище
с эпохами не по возрастанию собирает при открытии чужую историю.
"""
from __future__ import annotations

import dataclasses
import logging

import pytest

from awgbot.util.rsvjrn import event
from tests import jrnequiv
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import checked, sends
from tests.integration._reserve_open_layouts import duo, follow, gcreate, rounds

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _after_following(duo) -> int:
    """Основа следовала за гостем (применила «Гость1»), взяла эпоху и сделала «Пётр»; гостя нет, резерв
    перезагружен; новая сессия пары. Номер, по который резерв хранит её линию."""
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    follow(duo)
    gcreate(duo, "Гость1")
    rounds(duo)
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY", fork_i=int(duo.a.db.jrn_meta()["applied"]))
    duo.edit("Пётр")
    duo.gdb.close()
    duo.gdb, duo.g = None, None
    duo.b.rsv_update("rsv_in", state="idle")
    duo.a.rsv_update("rsv_out", state="home", step="", await_merge=False)
    duo.session(**{"in": "idle"})
    return int(duo.b.rsv_get("rsv_jrn_in")["last"])


def _ticks(duo, n: int = 4) -> list[tuple]:
    """Такты основы до резерва и обратно; всё, что ответил резерв."""
    back_all: list[tuple] = []
    for _ in range(n):
        duo.clock.advance(31)
        back = duo.a_to_b(duo.a.reserve_jrn_tick())
        back_all += back
        duo.b_to_a(back)
    return back_all


def _kept(duo) -> list[tuple[int, int]]:
    return [(event.head(r).e, event.head(r).n) for r in duo.b_keep.events()]


def test_after_following_the_line_history_reaches_the_reserve_in_a_row(duo):
    last = _after_following(duo)
    mine = [(x.e, x.i) for x in duo.a.db.jrn_events_after(0, 1000)]
    assert len({e for e, _i in mine}) == 2 and mine[0][1] == last + 1, f"условие: две эпохи после {last}: {mine}"
    back = _ticks(duo)
    assert not sends(back, "jneed") and not sends(back, "jstale"), back
    kept = [x for x in _kept(duo) if x[1] > last]
    assert kept == mine, kept
    assert [e for e, _n in _kept(duo)] == sorted(e for e, _n in _kept(duo)), "эпохи в хранилище не по возрастанию"
    assert duo.a.db.jrn_events_after(0, 1) == [], "подтверждённое не снято"
    res = duo.open_guest(button=False)
    assert (res.fork, res.guest_tail, res.base_tail, res.gap) == (mine[-1][1], 0, 0, 0), res
    with duo.as_guest():
        assert jrnequiv.diff(duo.a.db._connection(), duo.gdb._connection()) == [], "открытие собрало не базу основы"


def _sealed(duo, evs, e: int) -> list[bytes]:
    return [event.seal_event(duo.a.reserve_k(), duo.line, dataclasses.replace(x, e=e)) for x in evs]


def test_records_of_a_lower_epoch_are_history_only_ascending(duo):
    """Эпоха записей ниже эпохи сообщения — история: принимается подряд; ниже эпохи, которую резерв уже
    хранит до неё, — не продолжение линии: просьба снимка, ничего не пишется."""
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    last = int(duo.b.rsv_get("rsv_jrn_in")["last"])
    duo.a.db.jrn_raise(2, why="DUMMY")
    duo.edit("Пётр")
    evs = duo.a.db.jrn_events_after(last, 1000)
    half = len(evs) // 2
    body = {"line": duo.line, "e": 2, "from": evs[0].i, "n": half,
            "blob": b"".join(_sealed(duo, evs[:half], 1)).hex()}
    got = duo.b.reserve_jrn_in("jev", checked("jev", body))
    assert sends(got, "jack") == [("jack", {"line": duo.line, "i": evs[half - 1].i})], got
    body = {"line": duo.line, "e": 2, "from": evs[half].i, "n": len(evs) - half,
            "blob": b"".join(_sealed(duo, evs[half:], 2)).hex()}
    assert sends(duo.b.reserve_jrn_in("jev", checked("jev", body)), "jack")
    kept = _kept(duo)
    duo.a.db.update_client_fields(duo.a.db.list_clients()[0].id, name="DUMMY-later")
    more = duo.a.db.jrn_events_after(evs[-1].i, 1000)
    body = {"line": duo.line, "e": 2, "from": more[0].i, "n": len(more), "blob": b"".join(_sealed(duo, more, 1)).hex()}
    got = duo.b.reserve_jrn_in("jev", checked("jev", body))
    assert sends(got) == [("jneed", {"line": duo.line, "from": 0})], got
    assert _kept(duo) == kept


def test_missing_events_ask_for_a_snapshot_once(duo, caplog):
    """Номер, с которого резерв просит, у основы — дыра (его событие ушло хвостом): не досылка по кругу,
    а снимок; строка журнала — одна на эпизод."""
    last = _after_following(duo)
    gone = last + 2
    con = duo.a.db._connection()
    con.execute("DELETE FROM jrn_events WHERE i = ?", (gone,))
    con.commit()
    with caplog.at_level(logging.INFO, logger="awgbot.services"):
        back = _ticks(duo)
    assert [b["from"] for _k, b in sends(back, "jneed")] == [gone], back
    s = duo.a._jrn_sess()
    assert s.get("snap_why") and s.get("hold"), f"снимка не просит: {s}"
    asked = [r for r in caplog.records if r.funcName == "_jrn_snap_need"]
    assert len(asked) == 1, [r.getMessage() for r in asked]
