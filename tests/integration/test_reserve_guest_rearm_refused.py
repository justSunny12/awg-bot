"""Возврат права записи гостю, который сторож номеров не пустил, не оставляет хвоста с точкой, которую
основа заведомо не примет (journal/guestj.py: `_gj_rearm`; infra/db/jrn.py: `jrn_rearm(finalize_at)`).

Точка уступки дальше подтверждённого: отложенный хвост перед сменой эпохи откатывается по этой точке.
Откат и смена эпохи — одной транзакцией: сторож номеров отказал — хвост остаётся отложенным (точки
расхождения нет), основе он не идёт; прежде откат проходил отдельно, и хвост с точкой гостя слался
основе раз в минуту, а та каждый раз отказывала.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: вечная пересылка хвоста, который никто не примет, — правки гостя ждут разбора, которого
не будет, а основа пишет отказ в журнал каждую минуту.
"""
from __future__ import annotations

import pytest

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo
from tests.integration.test_reserve_guest_rearm import REARM, _opened
from tests.integration.test_reserve_guest_rearm_numbers import _guest_edit

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def test_a_rearm_refused_by_the_number_guard_leaves_the_tail_held_and_silent(duo):
    _opened(duo)
    _guest_edit(duo, "Отложенная")
    with duo.as_guest():
        e = int(duo.gdb.jrn_meta()["epoch"])
        duo.g.reserve_quorum_adopt(e + 1, "DUMMY-voter")
        held = [ev.i for ev in duo.gdb.jrn_tail_rows(("hold",))]
        assert held, "условие: хвост отложен"
        with duo.gdb.jrn_aside():                          # основа несла мои по первую запись хвоста, и после
            conn = duo.gdb._connection()                   # точки в журнале событие — сторож номеров откажет
            conn.execute("UPDATE jrn_meta SET applied = ? WHERE id = 1", (held[0],))
            conn.execute("INSERT INTO jrn_events (i, e, t, op, k, at) VALUES (?, ?, 'clients', 'U', '{}', ?)",
                         (held[-1] + 50, e + 1, "2026-01-01T00:00:00.000+03:00"))
        assert duo.g.guest_jrn_in("takeover", dict(REARM)) == []
        assert duo.gdb.jrn_meta()["holder"] == "peer", "право записи взято вопреки сторожу"
        assert [ev.i for ev in duo.gdb.jrn_tail_rows(("hold",))] == held and duo.gdb.jrn_tail_rows() == [], \
            "хвост откачен с точкой гостя, хотя эпоха не сменилась"
        assert duo.g.rsv_get("rsv_tail") == {} and not duo.g.rsv_get("rsv_qlog").get("rearm")
        for _ in range(3):
            duo.clock.advance(61)
            duo.g.__dict__.pop("_tail_sent_at", None)
            out = duo.g.guest_jrn_tick()
            assert not [k for k, _b in out if k == "jtail"], f"основе — хвост, который она не примет: {out}"
