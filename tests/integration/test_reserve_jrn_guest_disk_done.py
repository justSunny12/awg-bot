"""Журнал гостя на диске резерва снимается после его переноса основой «дома» (journal/gjdisk.py:
`reserve_gj_moved_st_part`; journal/c9deliver.py: `reserve_gj_disk_done`; session — `st.jrn.mine`).

Основа, вернувшаяся под прежней эпохой, забрала журнал гостя с диска резерва (эпоха выше него, перенос
путём «вернуть без резерва»). Когда правок больше не ждёт и всё своё резервом подтверждено, она говорит
в `st.jrn.mine` метку перенесённого (эпоха и номер); резерв снимает журнал гостя со своего диска — гость
не поднят, зона не поднимается, на диске журнал этой эпохи и не дальше перенесённого, — а его следующий
`st` без журнала гостя снимает метку основы. Условие не выполнено — журнал на диске цел.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: журнал гостя лежит на диске вечно, а метка снимка — вместе с ним; или снят журнал, в
котором есть неперенесённое.
"""
from __future__ import annotations

import types

import pytest

from awgbot.agent.reserve.journal.ship import RESEND_S
from awgbot.domain.services.reserve.journal import c9deliver
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import JCAPS
from tests.integration._reserve_open_layouts import duo, names
from tests.integration.test_reserve_jrn_guest_disk_epoch import _deliver_all, _gone

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _moved_home(duo, monkeypatch) -> int:
    """Основа дома забрала журнал гостя с диска резерва целиком, её события резерв подтвердил.
    Эпоха журнала гостя."""
    monkeypatch.setattr(c9deliver, "time", types.SimpleNamespace(monotonic=duo.clock.monotonic))
    g_e, _fork = _gone(duo)
    duo.b_to_a(duo.a_to_b(duo.a.reserve_jrn_tick()))
    _deliver_all(duo, [])
    assert duo.a.rsv_get("rsv_c9") == {}, "условие: перенос не закончился"
    for _ in range(3):
        duo.clock.advance(RESEND_S + 1)
        duo.tick()
    m = duo.a.db.jrn_meta()
    assert int(m["acked"]) == duo.a.db.jrn_last_i(), "условие: резерв подтвердил не всё"
    assert {"Гостевая", "Гостевая2"} <= set(names(duo.a.db))
    return g_e


def _disk(duo) -> list:
    return duo.b.guest_jrn_store().events()


def _mine(duo) -> dict:
    return duo.a.reserve_st_body()["jrn"]["mine"]


def test_the_reserve_drops_the_moved_guest_journal_and_the_primary_mark_goes_with_its_next_st(duo, monkeypatch):
    g_e = _moved_home(duo, monkeypatch)
    mine = _mine(duo)
    upto = int(duo.a.rsv_get("rsv_gj_moved")["upto"])
    assert mine.get("gj_moved") == {"e": g_e, "upto": upto} and "c9" not in mine, mine
    assert _disk(duo), "условие: журнал гостя на диске резерва"
    duo.b.reserve_keep_mine_in(mine)
    assert _disk(duo) == [], "журнал гостя после переноса остался на диске резерва"
    keep = duo.b.reserve_keep_view()
    assert "gj_e" not in keep, keep
    rm.st_in(duo.a, caps=JCAPS, jrn={"keep": keep}, **{"in": "idle"})
    assert duo.a.rsv_get("rsv_gj_moved") == {}, "метка перенесённого не снята словом резерва"
    assert "gj_moved" not in _mine(duo)


@pytest.mark.parametrize("why", ["hosting", "taking", "epoch", "beyond"])
def test_the_guest_journal_stays_when_the_word_does_not_fit(duo, monkeypatch, why):
    g_e = _moved_home(duo, monkeypatch)
    mine = dict(_mine(duo))
    gm = dict(mine["gj_moved"])
    if why in ("hosting", "taking"):
        duo.b.rsv_update("rsv_in", state="serving" if why == "hosting" else "taking")
    elif why == "epoch":
        gm["e"] = g_e + 3
    else:
        gm["upto"] = int(gm["upto"]) - 1
    before = _disk(duo)
    duo.b.reserve_keep_mine_in({**mine, "gj_moved": gm})
    assert _disk(duo) == before and before, f"журнал гостя снят, хотя слово не о нём ({why})"


def test_without_the_finished_transfer_the_primary_says_nothing(duo, monkeypatch):
    """Перенос идёт (отметка С9) или не всё своё подтверждено — метки в `st` нет."""
    monkeypatch.setattr(c9deliver, "time", types.SimpleNamespace(monotonic=duo.clock.monotonic))
    _gone(duo)
    duo.b_to_a(duo.a_to_b(duo.a.reserve_jrn_tick()))
    assert duo.a.rsv_get("rsv_c9"), "условие: перенос идёт"
    assert "gj_moved" not in _mine(duo)
