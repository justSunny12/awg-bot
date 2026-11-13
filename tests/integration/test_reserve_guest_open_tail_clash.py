"""Уступка эпохи гостем с неперенесённым хвостом из открытия, чьи номера заняли его новые решения
(journal/guestj_yield.py; journal/guestj_tail.py — перенос хвоста; journal/guestj.py — `jstale` и такт;
quorum/fence.py — принятие эпохи по пробе).

Открытие отложило хвостом записи гостя прежней эпохи; гость до первого такта записал решение — его
номера (с точки открытия + 1) совпали с номерами записей хвоста, — а первый такт хвост не перенёс
(отказ базы; дальше гость решений не пишет — своё ограждение «хвост не перенесён»). Уступка
эпохи откладывает неподтверждённые свои события в ту же таблицу по номерам — без защиты затёрла бы
записи хвоста из открытия. Теперь:

- уступка сначала переносит хвост из открытия (гость ещё держатель), затем идёт обычным путём — ни одна
  запись хвоста не потеряна, основа получает всё хвостом уступки;
- перенос снова не вышел — уступка ждёт (отметка переживает перезапуск), гость решений не пишет
  (ограждение базы), записи хвоста на месте; повтор — тактом журнала; вышло — та же уступка.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правки людей на резерве из хвоста из открытия молча пропадают; или гость пишет решения
после того, как эпоху взяла основа.
"""
from __future__ import annotations

import sqlite3
import types

import pytest

from awgbot.agent.reserve.journal import guestj_yield
from awgbot.agent.reserve.journal.ship import RESEND_S
from awgbot.util import rsvjrn
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo, gcreate, names, orphans
from tests.integration.test_reserve_guest_open_tail_yield import _opened_with_tail

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]

_GUEST = ("Гостевая", "Гостевая2", "Поздняя")


def _refused(*_a, **_k):
    raise sqlite3.OperationalError("DUMMY: database is locked")


def _clash(duo, monkeypatch) -> int:
    """Открытие с хвостом; решение гостя до первого такта — под номерами записей хвоста; первый такт —
    отказ базы (после него гость огорожен своим ограждением «хвост не перенесён»). Эпоха, открытая
    гостем."""
    monkeypatch.setattr(guestj_yield, "time", types.SimpleNamespace(monotonic=duo.clock.monotonic))
    opened = _opened_with_tail(duo, "Гостевая", "Гостевая2")
    gcreate(duo, "Поздняя")
    real = duo.gdb.jrn_rebase
    monkeypatch.setattr(duo.gdb, "jrn_rebase", _refused)
    with duo.as_guest():
        duo.g.guest_jrn_tick()
        assert duo.g.rsv_get("rsv_tail").get("open") is True, "условие: хвост из открытия не перенесён"
    monkeypatch.setattr(duo.gdb, "jrn_rebase", real)
    with duo.as_guest():
        m = duo.gdb.jrn_meta()
        mine = {x.i for x in duo.gdb.jrn_events_after(int(m["acked"]), 1000, epoch=opened)}
        tail = {x.i for x in duo.gdb.jrn_tail_rows(("open",))}
        assert mine & tail, f"условие: номера решения совпали с записями хвоста: {mine} {tail}"
    return opened


def _take(duo, opened: int) -> int:
    """Основа берёт эпоху выше открытой гостем; её точка."""
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=opened + 1)
    return int(duo.a.db.jrn_meta()["fork_i"])


def _yield(duo, how: str, opened: int, fork: int) -> list:
    with duo.as_guest():
        if how == "jstale":
            return duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": opened + 1, "F": fork})
        duo.g.reserve_quorum_adopt(opened + 1, "DUMMY-voter")
        return []


def _held_names(duo) -> list[str]:
    """Имена профилей, заведённых событиями хвоста гостя (откаченными или отложенными)."""
    with duo.as_guest():
        rows = duo.gdb.jrn_tail_rows(("wait", "hold"))
    return sorted(str((x.c or {}).get("name")) for x in rows if x.t == "clients" and x.op == "I")


def _to_primary(duo, out: list | None = None) -> None:
    """Хвост уступки — основе (через резерв), её ответ — гостю; `out` — такт гостя, уже отданный."""
    if out is None:
        with duo.as_guest():
            out = duo.g.guest_jrn_tick()
    assert [k for k, _b in out if k == "jtail"], out
    duo.b_to_guest(duo.a_to_b(duo.b_to_a(duo.guest_to_b(out))))
    got = names(duo.a.db)
    assert all(got.count(n) == 1 for n in _GUEST + ("Пётр",)), got
    assert orphans(duo.a.db) == []
    with duo.as_guest():
        assert duo.gdb.jrn_tail_rows(("wait", "hold")) == [], "хвост гостя не снят ответом основы"


@pytest.mark.parametrize("how", ["jstale", "probe"])
def test_the_yield_moves_the_open_tail_first_and_nothing_is_lost(duo, monkeypatch, how):
    opened = _clash(duo, monkeypatch)
    fork = _take(duo, opened)
    _yield(duo, how, opened, fork)
    with duo.as_guest():
        assert duo.gdb.jrn_meta()["holder"] == "peer", "гость не уступил"
        assert not duo.g.rsv_get("rsv_tail").get("open"), "хвост из открытия не перенесён до уступки"
        assert not duo.g.rsv_get("rsv_qlog").get("open_yield")
    assert _held_names(duo) == sorted(_GUEST), "запись хвоста из открытия затёрта"
    if how == "jstale":
        _to_primary(duo)


@pytest.mark.parametrize("how", ["jstale", "probe"])
def test_a_refused_move_defers_the_yield_and_no_decision_is_written(duo, monkeypatch, how):
    opened = _clash(duo, monkeypatch)
    fork = _take(duo, opened)
    with duo.as_guest():
        before = [(x.i, x.e, x.t, x.op) for x in duo.gdb.jrn_tail_rows(("open",))]
    real = duo.gdb.jrn_rebase
    monkeypatch.setattr(duo.gdb, "jrn_rebase", _refused)
    _yield(duo, how, opened, fork)
    with duo.as_guest():
        m = duo.gdb.jrn_meta()
        assert (m["holder"], m["role"], int(m["epoch"])) == ("self", "follower", opened), m
        assert [(x.i, x.e, x.t, x.op) for x in duo.gdb.jrn_tail_rows(("open",))] == before
        assert duo.g.rsv_get("rsv_qlog").get("open_yield", {}).get("e") == opened + 1
        with pytest.raises(Exception) as got:
            duo.gdb.create_client("DUMMY-refused", 1, "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00",
                                  "INV-DUMMY-refused")
        assert rsvjrn.is_refusal(got.value), got.value
    _yield(duo, how, opened, fork)                                 # повтор слова — всё так же ждёт
    with duo.as_guest():
        duo.g.guest_jrn_tick()                                     # срок повтора не подошёл
        assert duo.gdb.jrn_meta()["holder"] == "self"
    monkeypatch.setattr(duo.gdb, "jrn_rebase", real)
    duo.clock.advance(RESEND_S + 1)
    with duo.as_guest():
        out = duo.g.guest_jrn_tick()
        assert duo.gdb.jrn_meta()["holder"] == "peer", "уступка не состоялась после переноса"
        assert not duo.g.rsv_get("rsv_qlog").get("open_yield") and not duo.g.rsv_get("rsv_tail").get("open")
    assert _held_names(duo) == sorted(_GUEST), "запись хвоста из открытия затёрта"
    if how == "jstale":
        _to_primary(duo, out)


def test_a_deferred_yield_survives_a_guest_restart(duo, monkeypatch):
    opened = _clash(duo, monkeypatch)
    fork = _take(duo, opened)
    real = duo.gdb.jrn_rebase
    monkeypatch.setattr(duo.gdb, "jrn_rebase", _refused)
    _yield(duo, "jstale", opened, fork)
    monkeypatch.setattr(duo.gdb, "jrn_rebase", real)
    from awgbot.domain.services import Services
    with duo.as_guest():
        duo.g = Services(duo.gdb)                                  # перезапуск процесса гостя: память — заново
    with duo.as_guest():
        out = duo.g.guest_jrn_tick()
        assert duo.gdb.jrn_meta()["holder"] == "peer"
    _to_primary(duo, out)
