"""Решения новой эпохи гостя ложатся на диск резерва и после возврата права записи, и после открытия
с хвостом (journal/guestj.py: `_gj_stored`, `_gj_events`, `_gj_rearm_finish`; journal/guestj_tail.py:
`_gj_own_tail_unmoved`, `_gj_own_fence`).

Новая эпоха нумерует с точки, а прежние записи на диске идут дальше: отметка «что уже на диске»
считается по записям самой эпохи, а не по последнему номеру журнала на диске. Пока свой хвост ждёт
своего переноса, события новой эпохи не уходят ни на диск (сегмент эпохи отрезал бы прежние записи —
единственную копию хвоста), ни основе (иначе перезагрузка резерва потеряла бы их только здесь); после
переноса, который отказал (после возврата права записи и после открытия), гость ещё и решений не пишет
— до повтора.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: решение администратора ушло основе, а с диска резерва пропало при перезагрузке — базы
расходятся; или запись сегмента новой эпохи отрезает неперенесённый хвост.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.reserve.journal.ship import RESEND_S
from awgbot.util import rsvjrn
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import _FUTURE, _START, disk, duo, names, reopen
from tests.integration.test_reserve_guest_open_tail import _layout, _reopen, _tick
from tests.integration.test_reserve_guest_rearm import REARM
from tests.integration.test_reserve_guest_rearm_tail import _wait_tail

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _refuse_once(duo, monkeypatch) -> None:
    real = duo.gdb.jrn_rebase
    left = {"n": 1}

    def locked(*a, **k):
        if left["n"]:
            left["n"] -= 1
            raise sqlite3.OperationalError("DUMMY: database is locked")
        return real(*a, **k)
    monkeypatch.setattr(duo.gdb, "jrn_rebase", locked)


def _decide(duo, name: str) -> None:
    with duo.as_guest():
        duo.gdb.create_client(name, 1, _START, _FUTURE, f"INV-DUMMY-{name}")


def _sent_new(out: list, epoch: int) -> list:
    return [b for k, b in out if k == "jev" and b["e"] == epoch]


def test_after_a_refused_rearm_move_no_decision_is_written_and_the_later_one_survives_a_reboot(duo, monkeypatch):
    taken = _wait_tail(duo)
    _refuse_once(duo, monkeypatch)
    with duo.as_guest():
        duo.g.guest_jrn_tick()                                 # первый такт процесса — до слова
        duo.g.guest_jrn_in("takeover", dict(REARM))
        assert duo.g.rsv_get("rsv_qlog").get("rearm"), "условие: перенос отказал"
        with pytest.raises(Exception) as got:
            duo.gdb.create_client("В окне", 1, _START, _FUTURE, "INV-DUMMY-window")
        assert rsvjrn.is_refusal(got.value), got.value
        out = duo.g.guest_jrn_tick()
        assert not _sent_new(out, taken + 1), f"события новой эпохи ушли основе до переноса хвоста: {out}"
        duo.clock.advance(RESEND_S + 1)
        duo.g.guest_jrn_tick()                                 # повтор переноса — вышло
        m = duo.gdb.jrn_meta()
        assert (m["holder"], m["role"]) == ("self", "holder") and not duo.g.rsv_get("rsv_qlog").get("own_fence"), m
    _decide(duo, "После")
    with duo.as_guest():
        out = duo.g.guest_jrn_tick()
        assert _sent_new(out, taken + 1), out
        after = names(duo.gdb)
        fork = int(duo.gdb.jrn_meta()["fork_i"])
    assert [n for e, n in disk(duo) if n > fork and e == taken + 1], disk(duo)
    reopen(duo)
    with duo.as_guest():
        assert names(duo.gdb) == after and {"Гостевая", "После"} <= set(after), names(duo.gdb)
        assert "В окне" not in names(duo.gdb)


def test_an_open_tail_waiting_for_its_move_holds_new_decisions_back_until_the_disk_is_ready(duo, monkeypatch):
    _layout(duo, monkeypatch, "wait")
    res, _f = _reopen(duo)
    _refuse_once(duo, monkeypatch)
    _decide(duo, "Ранний")                                # до первого такта: после отказа переноса гость не пишет
    out = _tick(duo)
    out += _tick(duo)
    assert not _sent_new(out, res.epoch), f"событие новой эпохи ушло основе без диска: {out}"
    assert not [n for e, n in disk(duo) if e == res.epoch], "сегмент новой эпохи до переноса хвоста"
    duo.clock.advance(RESEND_S + 1)
    out = _tick(duo)
    assert _sent_new(out, res.epoch), out
    with duo.as_guest():
        mine = [x.i for x in duo.gdb.jrn_events_after(res.fork, 1000, epoch=res.epoch)]
        after = names(duo.gdb)
    assert [n for e, n in disk(duo) if e == res.epoch] == mine
    reopen(duo)
    with duo.as_guest():
        assert names(duo.gdb) == after and "Ранний" in after and after.count("Гостевая") == 1, names(duo.gdb)


def test_the_disk_mark_of_a_fresh_epoch_follows_its_own_records(duo, monkeypatch):
    """Процесс гостя поднят заново после переноса: отметка «на диске» — по записям его эпохи, а не по
    прежнему последнему номеру журнала на диске; следующее решение ложится."""
    from tests.integration.test_reserve_guest_rearm import _restart_guest
    _layout(duo, monkeypatch, "wait")
    res, _f = _reopen(duo)
    _tick(duo)
    _restart_guest(duo)
    _decide(duo, "Позже")
    with duo.as_guest():
        duo.g.guest_jrn_tick()
        mine = [x.i for x in duo.gdb.jrn_events_after(res.fork, 1000, epoch=res.epoch)]
    assert [n for e, n in disk(duo) if e == res.epoch] == mine, disk(duo)
