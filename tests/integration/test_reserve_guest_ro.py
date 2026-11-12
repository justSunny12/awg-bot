"""Факт «гостевой экземпляр только читает» у бота резерва и условия кнопки возврата записи
(journal/handover.py, pair/state.py, pair/screen.py): слово гостя `jro{e, at}` ставит и снимает
`rsv_in.guest_ro`, конец приёма его снимает; кнопка — только когда приём идёт, гость только читает
и второй сервер недоступен; нажатие проверяет заново и снимает факт одним шагом.

Мир — сервер «Alpha» в паре с «Beta» (tests/integration/_reserve_move.py), который несёт
пользователей «Beta» (`rsv_in` serving); живость второго сервера — `_lv.state`.

Цена ошибки: кнопка при живой основе — человек создаёт второго писателя, не зная об этом; факт
прошлого приёма, переживший его конец, — кнопка в новом приёме по чужому эпизоду; два слова гостю
от двух нажатий; слово, которое не ушло, а факт снят, — администратор не видит, что гость всё ещё
только читает.
"""
from __future__ import annotations

import itertools

import pytest

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

AT = "2026-10-21T03:12:00+05:00"


@pytest.fixture()
def svc(mv):
    s = mv.svc
    s.reserve_set_in("serving")
    return s


def _ro(svc) -> dict:
    return dict(svc.rsv_get("rsv_in").get("guest_ro") or {})


# ── слово гостя ─────────────────────────────────────────────────────────────

def test_the_word_of_the_guest_sets_and_clears_the_fact(svc):
    svc.reserve_guest_ro_in({"e": 7, "at": AT})
    assert _ro(svc) == {"e": 7, "at": AT} and svc.reserve_guest_ro_view() == {"e": 7, "at": AT}
    svc.reserve_guest_ro_in({"e": 0})
    assert _ro(svc) == {} and svc.reserve_guest_ro_view() == {}


def test_the_same_word_again_is_not_written(svc, monkeypatch):
    svc.reserve_guest_ro_in({"e": 7, "at": AT})
    writes = []
    real = svc.rsv_update

    def spy(key, **fields):
        writes.append((key, fields))
        return real(key, **fields)
    monkeypatch.setattr(svc, "rsv_update", spy)
    for _ in range(3):
        svc.reserve_guest_ro_in({"e": 7, "at": AT})        # на каждый hello
        svc.reserve_guest_ro_in({"e": "мусор"})              # не число — как «пишу»: факт снят…
        svc.reserve_guest_ro_in({"e": 7, "at": AT})        # …и снова поставлен
    assert len(writes) == 6, f"то же значение записано снова: {writes}"


def test_the_word_outside_of_hosting_is_ignored(mv):
    mv.svc.reserve_set_in("idle")
    mv.svc.reserve_guest_ro_in({"e": 7, "at": AT})
    assert _ro(mv.svc) == {} and mv.svc.reserve_guest_ro_view() == {}


@pytest.mark.parametrize("state", ["idle", "relay", "taking"])
def test_the_end_of_hosting_and_a_new_opening_drop_the_fact(svc, state):
    svc.reserve_guest_ro_in({"e": 7, "at": AT})
    svc.reserve_set_in(state)
    assert _ro(svc) == {}, f"факт прошлого приёма пережил переход в {state}"


@pytest.mark.parametrize("state", ["serving", "releasing"])
def test_the_fact_stays_while_hosting(svc, state):
    svc.reserve_guest_ro_in({"e": 7, "at": AT})
    svc.reserve_set_in(state)
    assert _ro(svc) == {"e": 7, "at": AT}


def test_a_transition_without_the_fact_writes_no_extra_field(mv):
    mv.svc.reserve_set_in("serving")
    mv.svc.reserve_set_in("idle")
    assert "guest_ro" not in mv.svc.rsv_get("rsv_in"), "переход без факта пишет лишнее поле"


# ── условия кнопки ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("serving,ro,down", list(itertools.product([True, False], repeat=3)))
def test_the_button_needs_hosting_a_read_only_guest_and_the_peer_down(mv, serving, ro, down):
    s = mv.svc
    s.reserve_set_in("serving" if serving else "releasing")
    if ro:
        s.reserve_guest_ro_in({"e": 7, "at": AT})
    s._lv.state = "down" if down else "suspect"
    why = s.reserve_guest_rearm_check()
    assert (why == "") == (serving and ro and down), (serving, ro, down, why)
    d = s.reserve_card_data()
    assert d["in_rearm"] is (serving and ro and down)
    # на возврате гость отдаёт эпоху сам — строки «только читает» нет
    assert bool(d["in_ro"]) is (ro and serving), "факт в карточке — не по слову гостя"


# ── нажатие ─────────────────────────────────────────────────────────────────

def _ready(svc) -> None:
    svc.reserve_guest_ro_in({"e": 7, "at": AT})
    svc._lv.state = "down"


def test_take_gives_the_rearm_word_and_drops_the_fact_so_a_second_press_gets_nothing(svc):
    _ready(svc)
    took = svc.reserve_guest_rearm_take()
    assert took == {"word": ("takeover", {"rearm": True}), "ro": {"e": 7, "at": AT}}, took
    assert _ro(svc) == {} and svc.reserve_guest_rearm_check()
    assert svc.reserve_guest_rearm_take() is None, "второе нажатие дало второе слово гостю"


def test_a_stale_press_changes_nothing(svc):
    _ready(svc)
    svc._lv.state = "ok"                                      # основа снова на связи
    assert svc.reserve_guest_rearm_take() is None
    assert _ro(svc) == {"e": 7, "at": AT}, "устаревшее нажатие сняло факт"


def test_undo_puts_the_fact_back_unless_the_guest_said_something_or_hosting_ended(svc):
    _ready(svc)
    took = svc.reserve_guest_rearm_take()
    svc.reserve_guest_rearm_undo(took["ro"])
    assert _ro(svc) == {"e": 7, "at": AT}, "слово не ушло — а факт не вернулся"
    took = svc.reserve_guest_rearm_take()
    svc.reserve_guest_ro_in({"e": 9, "at": AT})               # гость успел сказать своё
    svc.reserve_guest_rearm_undo(took["ro"])
    assert _ro(svc)["e"] == 9, "возврат факта перекрыл слово гостя"
    took = svc.reserve_guest_rearm_take()
    svc.reserve_set_in("idle")
    svc.reserve_guest_rearm_undo(took["ro"])
    assert _ro(svc) == {}, "факт вернулся после конца приёма"
