"""Гость, чей хвост из открытия не перенесён, решений не пишет (journal/guestj_tail.py:
`_gj_open_tail_try`, `_gj_own_fence`, `_gj_own_refence`; journal/guestj.py — такт и возврат).

Пока хвост из открытия ждёт своего переноса, события новой эпохи не уходят ни на диск резерва, ни
основе (`_gj_own_tail_unmoved`): правка, принятая в это окно, живёт только в базе гостя, и перезагрузка
резерва теряет её молча. Поэтому перенос, который не вышел (отказ базы) или которому сейчас нельзя
писать (базу огородил кворум), огораживает базу гостя своим ограждением «свой хвост не перенесён» —
правки отказывают человеку, а не пропадают. Повтор переноса — тактом раз в RESEND_S, на время
повтора своё ограждение снято; снял чужое ограждение кто-то другой — такт огораживает снова, пока
хвост ждёт. Перенёс — ограждение прочь, правки снова пишутся и ложатся на диск. Строка журнала службы
об ограждении — одна на эпизод.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правка администратора резерва, принятая после отказа переноса, пропадает при
перезагрузке резерва — без единого слова.
"""
from __future__ import annotations

import logging
import sqlite3

import pytest

from awgbot.agent.reserve.journal.ship import RESEND_S
from awgbot.util import rsvjrn
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo, gcreate, names, reopen
from tests.integration.test_reserve_guest_open_tail import _layout, _moved, _reopen, _tick

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _refused(*_a, **_k):
    raise sqlite3.OperationalError("DUMMY: database is locked")


def _role(duo) -> tuple[str, str]:
    with duo.as_guest():
        m = duo.gdb.jrn_meta()
        return m["holder"], m["role"]


def _write_refused(duo, name: str) -> None:
    with pytest.raises(Exception) as got:
        gcreate(duo, name)
    assert rsvjrn.is_refusal(got.value), got.value


def _fence_said(caplog) -> int:
    return sum(1 for r in caplog.records if r.name == "awgbot.services" and r.funcName == "_gj_own_fence"
               and r.levelno == logging.WARNING)


def test_a_decision_after_a_refused_move_is_refused_and_nothing_is_lost(duo, monkeypatch, caplog):
    _layout(duo, monkeypatch, "wait")
    res, f = _reopen(duo)
    real = duo.gdb.jrn_rebase
    monkeypatch.setattr(duo.gdb, "jrn_rebase", _refused)
    with caplog.at_level(logging.WARNING, logger="awgbot.services"):
        _tick(duo)
        assert _role(duo) == ("self", "follower"), "перенос отказал, а гость пишет решения"
        _write_refused(duo, "ВОкне")
        duo.clock.advance(RESEND_S + 1)
        _tick(duo)                                        # повтор — снова отказ
        assert _role(duo) == ("self", "follower")
    assert _fence_said(caplog) == 1, [r.getMessage() for r in caplog.records]
    monkeypatch.setattr(duo.gdb, "jrn_rebase", real)
    duo.clock.advance(RESEND_S + 1)
    _tick(duo)
    _moved(duo, res, f)
    assert _role(duo) == ("self", "holder"), "хвост перенесён, а ограждение осталось"
    with duo.as_guest():
        assert not duo.g.rsv_get("rsv_qlog").get("own_fence"), duo.g.rsv_get("rsv_qlog")
    gcreate(duo, "После")
    _tick(duo)
    reopen(duo)                                           # перезагрузка резерва
    got = names(duo.gdb)
    assert "После" in got and "ВОкне" not in got, got


def test_no_accepted_decision_is_lost_by_a_reboot_after_a_refused_move(duo, monkeypatch):
    """Свойство целиком, без механизма: правка, которую гость принял после отказа переноса, переживает
    перезагрузку резерва; не принял — человек видел отказ."""
    _layout(duo, monkeypatch, "wait")
    _reopen(duo)
    monkeypatch.setattr(duo.gdb, "jrn_rebase", _refused)
    _tick(duo)
    try:
        gcreate(duo, "ВОкне")
    except Exception as e:                                # noqa: BLE001 — отказ человеку: терять нечего
        assert rsvjrn.is_refusal(e), e
        return
    _tick(duo)
    reopen(duo)
    assert "ВОкне" in names(duo.gdb), "принятая правка гостя пропала при перезагрузке резерва"


def test_the_own_fence_is_marked_under_a_foreign_fence_and_restored_when_it_goes(duo, monkeypatch):
    """Кворум огородил гостя к первому такту: переносить сейчас нельзя — отметка «своё нужно»;
    кворум снял своё — такт огораживает снова, пока хвост ждёт; повтор по сроку переносит."""
    _layout(duo, monkeypatch, "wait")
    res, f = _reopen(duo)
    with duo.as_guest():
        assert duo.gdb.jrn_fence(why="DUMMY: кворум без большинства") is not None
        duo.g.__dict__["_quo_fenced"] = True
    _tick(duo)
    with duo.as_guest():
        assert duo.gdb.jrn_tail_rows(("open",)), "подготовка: хвост перенесён под чужим ограждением"
        assert duo.g.rsv_get("rsv_qlog").get("own_fence"), "под чужим ограждением отметка своего не поставлена"
        duo.g.__dict__["_quo_fenced"] = False
        duo.gdb.jrn_unfence(why="DUMMY: кворум снова есть")
    _tick(duo)                                            # срок повтора не подошёл — только своё ограждение
    assert _role(duo) == ("self", "follower"), "чужое снято — гость пишет при неперенесённом хвосте"
    _write_refused(duo, "ВОкне")
    duo.clock.advance(RESEND_S + 1)
    _tick(duo)
    _moved(duo, res, f)
    assert _role(duo) == ("self", "holder")


def test_the_return_lifts_the_own_fence_to_move_the_tail_first(duo, monkeypatch):
    """Возврат при своём ограждении: держатель переносит хвост до передачи права записи (ограждение
    на это время снято), основе — его события, а не число непереданного."""
    _layout(duo, monkeypatch, "wait")
    res, _f = _reopen(duo)
    real = duo.gdb.jrn_rebase
    monkeypatch.setattr(duo.gdb, "jrn_rebase", _refused)
    _tick(duo)
    monkeypatch.setattr(duo.gdb, "jrn_rebase", real)
    assert _role(duo) == ("self", "follower"), "подготовка: своё ограждение не легло"
    with duo.as_guest():
        rel = duo.g.guest_jrn_release()
        assert duo.gdb.jrn_tail_rows(("open",)) == [], "возврат не перенёс хвост под своим ограждением"
        assert "unmoved" not in rel, rel
        assert duo.gdb.jrn_meta()["holder"] == "peer"


def test_the_return_still_counts_a_tail_it_could_not_move(duo, monkeypatch):
    """Перенос при возврате снова отказал — эпоха всё равно уходит основе, непереданное — числом."""
    _layout(duo, monkeypatch, "wait")
    res, _f = _reopen(duo)
    monkeypatch.setattr(duo.gdb, "jrn_rebase", _refused)
    _tick(duo)
    with duo.as_guest():
        left = len(duo.gdb.jrn_tail_rows(("open",)))
        rel = duo.g.guest_jrn_release()
        assert rel.get("unmoved") == left and duo.gdb.jrn_meta()["holder"] == "peer", rel
