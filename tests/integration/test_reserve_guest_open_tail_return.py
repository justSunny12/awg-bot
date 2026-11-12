"""Хвост из открытия при обычном возврате пользователей (journal/guestj.py: `guest_jrn_drained`,
`guest_jrn_release`; journal/guestj_tail.py: `_gj_open_tail_do`).

Возврат не ждёт хвоста из открытия впустую: основе он не идёт никогда, и «основа подтвердила всё моё»
от него не зависит. Держатель ещё гость — до передачи права он переносит хвост сам, перенесённое
уходит основе его событиями; держатель уже не он (уступил эпоху) — хвост не переносится, и об этом
строка журнала с числом записей.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: возврат держится десять минут впустую, а хвост пропадает молча вместе с зоной.
"""
from __future__ import annotations

import logging
import sqlite3

import pytest

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo, names
from tests.integration.test_reserve_guest_open_tail import _layout, _reopen, _tick
from tests.integration.test_reserve_guest_open_tail_yield import _opened_with_tail, _yield

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _left_said(caplog) -> list[tuple]:
    return [tuple(r.args) for r in caplog.records if r.levelno == logging.WARNING and r.name == "awgbot.services"
            and isinstance(r.args, tuple) and len(r.args) == 1 and r.funcName == "guest_jrn_release"]


def test_a_yielded_guest_is_drained_at_once_and_the_unmoved_open_tail_is_counted(duo, caplog):
    opened = _opened_with_tail(duo, "Гостевая", "Гостевая2")
    _yield(duo, "jstale", opened)
    with duo.as_guest():
        n = len(duo.gdb.jrn_tail_rows(("open",)))
        assert n, "условие: хвост из открытия ждёт"
        assert duo.g.guest_jrn_drained(), "возврат ждёт хвоста, который основе не уйдёт"
        with caplog.at_level(logging.WARNING, logger="awgbot.services"):
            duo.g.guest_jrn_release()
    assert _left_said(caplog) == [(n,)], [r.getMessage() for r in caplog.records]


def test_a_holder_moves_the_open_tail_before_handing_the_epoch_over(duo, monkeypatch, caplog):
    _layout(duo, monkeypatch, "wait")
    res, _f = _reopen(duo)
    real = duo.gdb.jrn_rebase

    def refused(*_a, **_k):
        raise sqlite3.OperationalError("DUMMY: database is locked")
    monkeypatch.setattr(duo.gdb, "jrn_rebase", refused)
    _tick(duo)
    monkeypatch.setattr(duo.gdb, "jrn_rebase", real)
    with duo.as_guest():
        assert duo.gdb.jrn_tail_rows(("open",)), "условие: хвост из открытия не перенесён"
        assert duo.g.guest_jrn_drained()
        with caplog.at_level(logging.WARNING, logger="awgbot.services"):
            rel = duo.g.guest_jrn_release()
        assert duo.gdb.jrn_tail_rows(("open",)) == [], "держатель отдал эпоху, не перенеся хвост"
        got = names(duo.gdb)
        assert got.count("Гостевая") == 1 and got.count("Гостевая2") == 1, got
        mine = duo.gdb.jrn_events_after(res.fork, 1000, epoch=res.epoch)
        assert mine and rel["last"] == mine[-1].i and rel["epoch"] == res.epoch, (rel, [x.i for x in mine])
        out = duo.g.guest_jrn_tick()
    assert [b for k, b in out if k == "jev" and b["e"] == res.epoch], f"перенесённое основе не идёт: {out}"
    assert _left_said(caplog) == []
