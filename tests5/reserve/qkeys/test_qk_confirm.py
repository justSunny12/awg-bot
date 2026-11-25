"""Подтверждения держателей ключа кворума: слово `qkeys_ok`, отпечаток в снимке шлюза, «шлюз отдавал точку», точка."""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X
from awgbot.agent.reserve.quorum.model import QKEYS_RESEND_S
from awgbot.agent.wire.gwchan.doc import QuorumPoint
from tests5.reserve.qkeys._make import codes, make, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


# ── слово второго сервера ────────────────────────────────────────────────────
def test_word_of_the_other_line_is_not_mine(tmp_path, caplog):
    rig = make(tmp_path)
    rig.sync(1, 2)
    raw = rig.raw()
    assert rig.side.ok_in(replace(rig.ok_word(), l="b")) is False
    assert rig.raw() == raw and codes(caplog).count("qkeys_ok_foreign") == 0
    rig.unpair()
    assert rig.side.ok_in(rig.ok_word()) is False and rig.raw() == raw


def test_matching_word_confirms_the_second_server_only(tmp_path):
    rig = make(tmp_path)
    rig.sync(1, 2)
    assert rig.side.ok_in(rig.ok_word()) is True
    assert [(h.x, h.ok) for h in rig.rec().holders] == [(RESERVE_X, True), (2, False), (3, False)]


@pytest.mark.parametrize("spoil", [
    lambda w: replace(w, m_gen=w.m_gen + 1), lambda w: replace(w, mf="00" * 8), lambda w: replace(w, c_gen=w.c_gen + 1),
    lambda w: replace(w, q_gen=w.q_gen + 1), lambda w: replace(w, qf="00" * 8), lambda w: replace(w, qf=None),
], ids=["m_gen", "mf", "c_gen", "q_gen", "qf", "no_qf"])
def test_word_about_other_keys_confirms_nothing(tmp_path, caplog, spoil):
    """Цена ошибки: подтверждение не тех ключей включает голосование, а у второго сервера точки нет."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    raw = rig.raw()
    assert rig.side.ok_in(spoil(rig.ok_word())) is True
    assert rig.raw() == raw and not rig.holder(RESERVE_X).ok
    assert codes(caplog).count("qkeys_ok_foreign") == 1
    rig.shift(QKEYS_RESEND_S)
    rig.side.tick()
    assert len(rig.words()) == 2, "слово не повторено"


def test_word_with_a_polynomial_when_there_is_none_confirms_nothing(tmp_path, caplog):
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.side.ok_in(replace(rig.ok_word(), q_gen=1, qf="00" * 8)) is True
    assert codes(caplog).count("qkeys_ok_foreign") == 1 and rig.raw() is None
    rig.shift(QKEYS_RESEND_S)
    rig.side.tick()
    assert len(rig.words()) == 2


def test_late_confirmation_of_the_previous_polynomial_does_not_confirm_the_new(tmp_path):
    """Цена ошибки: `qkeys_ok` прежнего многочлена, пришедший после смены порога, закрывает новый."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    late = rig.ok_word()
    rig.sync(1, 2)
    assert rig.side.ok_in(late) is True
    assert not rig.holder(RESERVE_X).ok


def test_repeated_confirmation_writes_nothing(tmp_path):
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.side.ok_in(rig.ok_word())
    raw, writes = rig.raw(), rig.state.writes
    rig.side.ok_in(rig.ok_word())
    assert rig.raw() == raw and rig.state.writes == writes


def test_confirmation_without_a_polynomial_stops_the_repeat(tmp_path):
    rig = make(tmp_path)
    rig.side.tick()
    assert len(rig.words()) == 1
    assert rig.side.ok_in(rig.ok_word()) is True
    rig.shift(QKEYS_RESEND_S * 2)
    rig.side.tick()
    assert len(rig.words()) == 1 and rig.raw() is None


# ── отпечаток в снимке шлюза ─────────────────────────────────────────────────
@pytest.mark.parametrize("over, ok", [({}, True), ({"qf": ""}, True), ({"qf": "00" * 8}, False), ({"q": 7}, False),
                                      ({"q": 7, "qf": ""}, False)])
def test_snapshot_confirms_by_number_and_print(tmp_path, over, ok):
    """Цена ошибки: шлюз с точкой другого многочлена числится подтвердившим."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.snap(2, **over)
    assert [(h.x, h.ok) for h in rig.rec().holders] == [(RESERVE_X, False), (2, False), (3, ok)]


def test_snapshot_with_the_previous_polynomial_takes_the_confirmation_back(tmp_path):
    rig = make(tmp_path)
    one = rig.sync(1, 2)
    rig.sync(1, 2)
    rig.snap(1)
    assert rig.holder(2).ok
    writes = rig.state.writes
    rig.snap(1)
    assert rig.state.writes == writes, "то же подтверждение записано снова"
    rig.snap(1, q=one.q_gen, qf=one.qf)
    assert not rig.holder(2).ok


def test_snapshot_with_nothing_to_confirm_keeps_the_record(tmp_path):
    rig = make(tmp_path)
    rig.snap(1)
    assert rig.raw() is None
    rig.sync(1, 2)
    raw, writes = rig.raw(), rig.state.writes
    rig.side.gw_snap(1, None)
    rig.snap(5)
    assert rig.raw() == raw and rig.state.writes == writes
    rig.drop()
    raw, writes = rig.raw(), rig.state.writes
    rig.snap(1, q=1)
    assert rig.raw() == raw and rig.state.writes == writes


def test_all_holders_confirmed_is_seen_by_the_reader(tmp_path):
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.side.ok_in(rig.ok_word())
    rig.snap(1)
    assert not all(h.ok for h in rig.side.info().holders)
    rig.snap(2)
    assert all(h.ok for h in rig.side.info().holders)


# ── «шлюз отдавал точку» ─────────────────────────────────────────────────────
def test_given_point_of_the_current_polynomial_marks_the_keys_once(tmp_path, caplog):
    """Цена ошибки: точку отдали второй стороне, а ключ переезда остался прежним."""
    rig = make(tmp_path)
    done = rig.sync(1, 2)
    assert rig.keys.marked() is None
    rig.snap(1, pg=done.qf)
    mark = rig.keys.marked()
    assert mark is not None and (mark.by, mark.gen) == ("share", rig.keys.gens()[0])
    rig.shift(60)
    rig.snap(1, pg=done.qf)
    assert rig.keys.marked() == mark and codes(caplog).count("qkeys_point_given") == 1


def test_given_point_of_a_previous_polynomial_of_the_same_m_marks_the_keys(tmp_path):
    rig = make(tmp_path)
    one = rig.sync(1, 2)
    rig.sync(1, 2)
    rig.snap(1, q=one.q_gen, qf=one.qf, pg=one.qf)
    assert rig.keys.marked() is not None and rig.keys.marked().by == "share"
    (tmp_path / "dropped").mkdir()
    rig2 = make(tmp_path / "dropped")
    gone = rig2.sync(1, 2)
    rig2.drop()
    rig2.snap(1, q=gone.q_gen, qf=gone.qf, pg=gone.qf)
    assert rig2.keys.marked() is not None, "точка снятого многочлена того же поколения не замечена"


def test_foreign_given_print_marks_nothing_and_is_told_once(tmp_path, caplog):
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.snap(1, pg="00" * 8)
    rig.snap(1, pg="00" * 8)
    assert rig.keys.marked() is None and codes(caplog).count("qkeys_pg_foreign") == 1
    rig.snap(2, pg="00" * 8)
    assert codes(caplog).count("qkeys_pg_foreign") == 2


def test_given_point_of_a_previous_generation_of_m_marks_nothing(tmp_path):
    """Цена ошибки: точка прежнего `M` заводит новое поколение — ключи меняются без причины."""
    rig = make(tmp_path)
    done = rig.sync(1, 2)
    rig.renew()
    rig.snap(1, pg=done.qf)
    assert rig.keys.marked() is None


def test_empty_given_print_is_nothing(tmp_path, caplog):
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.snap(1)
    rig.side.gw_snap(2, None)
    assert rig.keys.marked() is None
    assert [c for c in codes(caplog) if c != "qkeys_new"] == []


# ── точка шлюза ──────────────────────────────────────────────────────────────
def test_point_of_a_gateway_holder(tmp_path):
    """Цена ошибки: шлюз получает точку соседа — две одинаковые точки ключ не собирают."""
    rig = make(tmp_path)
    assert rig.side.point(1) is None
    rig.sync(1, 2)
    rec = rig.rec()
    ys = dict(rec.points)
    for slot in (1, 2):
        x = slot + GATEWAY_X0
        assert rig.side.point(slot) == QuorumPoint(x=x, y=ys[x], q_gen=rec.q_gen, qf=rec.qf)
    assert ys[2] != ys[3] and rig.side.point(3) is None and rig.side.point(0) is None
    rig.drop()
    assert rig.side.point(1) is None
