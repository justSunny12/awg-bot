"""Свой хвост после возврата права записи гостю под чужим ограждением (journal/guestj_tail.py:
`_gj_own_fence`, `_gj_own_refence`; infra/db jrn `_jrn_meta_set` — запись уступки; journal/guestj.py —
`jstale`; quorum/fence.py — принятие эпохи по пробе).

Возврат права записи гостю, а перенос его хвоста отказал — гость решений не пишет (своё ограждение
базы), повтор переноса — тактом. Если базу в это время огородил кто-то другой (кворум без
большинства, «вебхук не здесь»), отметка «своё ограждение нужно» всё равно на месте: снимут чужое —
такт огораживает базу снова, пока хвост не перенесён. А если гость всё же успел записать решение под
номерами записей этого хвоста (номера новой эпохи — с точки), уступка эпохи не заменяет их своими
записями: она отказывает, ничего не меняя, и идёт после переноса.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правки людей на резерве из хвоста гостя молча заменены записями уступки; гость пишет
решения, которые не ложатся на диск резерва, при неперенесённом хвосте.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.reserve.journal.ship import RESEND_S
from awgbot.util import rsvjrn
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo, gcreate, names, orphans
from tests.integration.test_reserve_guest_rearm import REARM
from tests.integration.test_reserve_guest_rearm_tail import _wait_tail

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _refused(*_a, **_k):
    raise sqlite3.OperationalError("DUMMY: database is locked")


def _role(duo) -> tuple[str, str]:
    m = duo.gdb.jrn_meta()
    return m["holder"], m["role"]


def _wait_rows(duo) -> list[tuple]:
    return [(x.i, x.e, x.t, x.op, x.k, x.c) for x in duo.gdb.jrn_tail_rows(("wait",))]


def _refused_under_foreign(duo, monkeypatch) -> list[tuple]:
    """Возврат права записи; перенос хвоста отказал; кворум огородил базу поверх; повтор переноса под
    чужим ограждением снова отказал. Строки хвоста к отправке."""
    _wait_tail(duo)
    duo.real_rebase = duo.gdb.jrn_rebase
    monkeypatch.setattr(duo.gdb, "jrn_rebase", _refused)
    with duo.as_guest():
        duo.g.guest_jrn_in("takeover", dict(REARM))
        assert _role(duo) == ("self", "follower") and duo.g.rsv_get("rsv_qlog").get("own_fence"), \
            "условие: своё ограждение после отказа переноса"
        duo.g.__dict__["_quo_fenced"] = True                    # чужое ограждение поверх своего
        duo.clock.advance(RESEND_S + 1)
        duo.g.guest_jrn_tick()                                  # повтор переноса — снова отказ
        assert _role(duo) == ("self", "follower")
        return _wait_rows(duo)


def _lift_foreign(duo) -> None:
    duo.g.__dict__["_quo_fenced"] = False
    duo.gdb.jrn_unfence(why="DUMMY: кворум снова есть")


def test_the_own_fence_mark_stays_under_a_foreign_fence_and_the_tick_restores_the_fence(duo, monkeypatch):
    rows = _refused_under_foreign(duo, monkeypatch)
    with duo.as_guest():
        assert duo.g.rsv_get("rsv_qlog").get("own_fence"), "под чужим ограждением отметка своего снята"
        _lift_foreign(duo)
        duo.g.guest_jrn_tick()                                  # срок повтора не подошёл — только своё ограждение
        assert _role(duo) == ("self", "follower"), "чужое снято — гость пишет при неперенесённом хвосте"
        with pytest.raises(sqlite3.IntegrityError) as got:
            gcreate(duo, "ВОкне")
        assert rsvjrn.is_refusal(got.value), got.value
        assert _wait_rows(duo) == rows
    monkeypatch.setattr(duo.gdb, "jrn_rebase", duo.real_rebase)
    duo.clock.advance(RESEND_S + 1)
    with duo.as_guest():
        duo.g.guest_jrn_tick()
        assert _role(duo) == ("self", "holder") and duo.gdb.jrn_tail_rows(("wait", "hold")) == []
        assert not duo.g.rsv_get("rsv_qlog").get("own_fence") and not duo.g.rsv_get("rsv_qlog").get("rearm")
        assert names(duo.gdb).count("Гостевая") == 1 and orphans(duo.gdb) == []


@pytest.mark.parametrize("how", ["probe", "jstale"])
def test_a_yield_does_not_replace_the_unmoved_tail_rows_with_the_same_numbers(duo, monkeypatch, how):
    """Гость успел записать решение в окне между снятием чужого ограждения и тактом — его номера те же,
    что у записей хвоста к отправке; уступка эпохи отказывает целиком, хвост цел; после переноса —
    уступка обычным путём, правки и хвоста, и окна — по разу."""
    rows = _refused_under_foreign(duo, monkeypatch)
    with duo.as_guest():
        _lift_foreign(duo)
        gcreate(duo, "ВОкне")                                   # до такта: своё ограждение ещё не вернулось
        m = duo.gdb.jrn_meta()
        mine = {x.i for x in duo.gdb.jrn_events_after(int(m["acked"]), 1000, epoch=int(m["epoch"]))}
        assert mine & {r[0] for r in rows}, "условие: номера решения совпали с записями хвоста"
        before = (dict(m), names(duo.gdb))
        if how == "probe":
            duo.g.reserve_quorum_adopt(int(m["epoch"]) + 1, "DUMMY-voter")
            assert not duo.g.rsv_get("rsv_qlog").get("adopted"), "отметка принятия без принятия"
        else:
            assert duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": int(m["epoch"]) + 1,
                                                 "F": int(m["acked"])}) == []
        assert _wait_rows(duo) == rows, "запись уступки заменила строки неперенесённого хвоста"
        assert duo.gdb.jrn_tail_rows(("hold",)) == []
        assert (duo.gdb.jrn_meta(), names(duo.gdb)) == before, "отказ уступки что-то поменял"
    monkeypatch.setattr(duo.gdb, "jrn_rebase", duo.real_rebase)
    duo.clock.advance(RESEND_S + 1)
    with duo.as_guest():
        duo.g.guest_jrn_tick()                                  # повтор переноса — вышел
        assert duo.gdb.jrn_tail_rows(("wait",)) == []
        got = names(duo.gdb)
        assert got.count("Гостевая") == 1 and got.count("ВОкне") == 1 and orphans(duo.gdb) == [], got
        e = int(duo.gdb.jrn_meta()["epoch"])
        duo.g.reserve_quorum_adopt(e + 1, "DUMMY-voter")
        assert duo.gdb.jrn_meta()["holder"] == "peer", "после переноса уступка не прошла"
