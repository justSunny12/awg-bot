"""Слово `qkeys` второму серверу, такт стороны ключей кворума, удаление пары и новая сессия."""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X
from awgbot.agent.reserve.quorum.model import QKEYS_RESEND_S
from awgbot.agent.wire.quorum.words import QKeys
from tests5.reserve.pair_keys._make import Rollback
from tests5.reserve.qkeys._make import codes, make, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


# ── тело слова ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("role, line", [("inviter", "a"), ("acceptor", "b")])
def test_word_carries_the_code_box_and_the_polynomial(tmp_path, role, line):
    """Цена ошибки: второй сервер получает точку не того многочлена и не откроет пакет при переезде."""
    rig = make(tmp_path, role=role)
    rig.sync(1, 2)
    (word,) = rig.words()
    rec, box = rig.rec(), rig.keys.code_box()
    assert word == QKeys(l=line, m_gen=box.gen, x=RESERVE_X, c_gen=rig.keys.info().code, cy=box.point, cbox=box.box,
                         mf=box.mf, q_gen=rec.q_gen, thr=rec.t, y=dict(rec.points)[RESERVE_X], qbox=rec.box,
                         qf=rec.qf)


def test_word_without_a_polynomial_carries_the_code_box_only(tmp_path):
    rig = make(tmp_path)
    rig.side.tick()
    (word,) = rig.words()
    box = rig.keys.code_box()
    assert (word.l, word.m_gen, word.x, word.cy, word.cbox, word.mf) == ("a", box.gen, RESERVE_X, box.point, box.box,
                                                                         box.mf)
    assert (word.q_gen, word.thr, word.y, word.qbox, word.qf) == (None,) * 5 and rig.raw() is None


def test_polynomial_of_a_previous_generation_of_m_is_not_said(tmp_path):
    """Цена ошибки: точка многочлена прежнего `M` уходит с ящиком кода нового — второй сервер собирает не тот ключ."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.renew()
    rig.side.tick()
    word = rig.words()[-1]
    assert len(rig.words()) == 2 and word.m_gen == 2 == rig.keys.gens()[0]
    assert (word.q_gen, word.thr, word.y, word.qbox, word.qf) == (None,) * 5


def test_no_code_box_no_word(tmp_path, caplog):
    rig = make(tmp_path)
    rig.keys.no_box = True
    assert rig.sync(1, 2).ok
    rig.side.tick()
    assert rig.words() == [] and rig.holder(RESERVE_X).said_at is None and "qkeys_say" not in codes(caplog)
    rig.keys.no_box = False
    rig.side.tick()
    assert len(rig.words()) == 1 and rig.holder(RESERVE_X).said_at == rig.clock.moment()


# ── повтор ───────────────────────────────────────────────────────────────────
def test_unconfirmed_word_is_repeated_on_the_term(tmp_path):
    """Цена ошибки: потерянное слово не повторяется — второй сервер без точки; либо повтор каждым тактом."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.side.tick()
    rig.shift(QKEYS_RESEND_S - 1)
    rig.side.tick()
    assert len(rig.words()) == 1
    rig.shift(1)
    rig.side.tick()
    rig.side.tick()
    assert len(rig.words()) == 2 and rig.words()[0] == rig.words()[1]


def test_confirmed_word_is_not_repeated(tmp_path):
    rig = make(tmp_path)
    rig.sync(1, 2)
    at = rig.holder(RESERVE_X).said_at
    assert rig.side.ok_in(rig.ok_word())
    rig.shift(QKEYS_RESEND_S * 3)
    rig.side.tick()
    assert len(rig.words()) == 1 and rig.holder(RESERVE_X).said_at == at


def test_unsent_word_is_tried_again_by_the_next_tick(tmp_path):
    rig = make(tmp_path)
    rig.say(False)
    rig.side.tick()
    rig.side.tick()
    assert len(rig.words()) == 2
    rig.say(True)
    rig.side.tick()
    rig.side.tick()
    assert len(rig.words()) == 3


def test_new_polynomial_is_said_at_once(tmp_path):
    rig = make(tmp_path)
    rig.side.tick()
    rig.sync(1, 2)
    rig.sync(1, 2)
    assert [w.q_gen for w in rig.words()] == [None, 1, 2]
    rig.say(False)
    rig.sync(1, 2)
    rig.say(True)
    rig.side.tick()
    assert [w.q_gen for w in rig.words()][-2:] == [3, 3] and rig.holder(RESERVE_X).said_at is not None


@pytest.mark.parametrize("how", ["session_new", "restart"])
def test_new_session_and_restart_say_the_word_once_more(tmp_path, how):
    """Цена ошибки: второй сервер восстановлен из копии без ключей, а слово ему больше не идёт."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.side.ok_in(rig.ok_word())
    rig.snap(1)
    raw = rig.raw()
    if how == "restart":
        rig.restart()
    else:
        rig.side.session_new()
    rig.side.tick()
    rig.side.tick()
    assert len(rig.words()) == 2 and rig.words()[0] == rig.words()[1]
    assert rig.raw() == raw and rig.holder(RESERVE_X).ok and rig.holder(2).ok


# ── пары нет ─────────────────────────────────────────────────────────────────
def test_tick_without_a_pair_drops_the_record(tmp_path):
    """Цена ошибки: запись прежней пары доживает до нового сопряжения и сходит за годную."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.sync(1, 2)
    rig.unpair()
    rig.side.tick()
    assert rig.raw() is None and rig.side.info() is None and len(rig.words()) == 2
    rig.pair()
    done = rig.sync(1, 2)
    assert (done.q_gen, done.first) == (1, True) and rig.rec().old_qf == ()


def test_tick_without_a_pair_and_a_record_writes_nothing(tmp_path):
    rig = make(tmp_path, paired=False)
    rig.side.tick()
    rig.side.tick()
    assert rig.state.writes == 0 and rig.words() == [] and rig.touched() == []


def test_unpaired_drops_the_record_with_the_callers_transaction(tmp_path):
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.sync(1, 2)
    with rig.kernel.tx(immediate=True, owner="reserve"):
        rig.side.unpaired()
    assert rig.raw() is None and rig.side.info() is None
    done = rig.sync(1, 2)
    assert (done.q_gen, done.first) == (1, True) and rig.rec().old_qf == ()


def test_unpaired_in_a_rolled_back_transaction_keeps_the_record(tmp_path):
    """Цена ошибки: удаление пары откатилось, а ключ кворума пропал — голосование выключено у живой пары."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    raw = rig.raw()
    with pytest.raises(Rollback):
        with rig.kernel.tx(immediate=True, owner="reserve"):
            rig.side.unpaired()
            raise Rollback()
    assert rig.raw() == raw


def test_unpaired_without_a_record_writes_nothing_and_the_word_goes_anew(tmp_path):
    rig = make(tmp_path)
    rig.side.tick()
    rig.side.ok_in(rig.ok_word())
    with rig.kernel.tx(immediate=True, owner="reserve"):
        rig.side.unpaired()
    assert rig.state.writes == 0
    rig.side.tick()
    assert len(rig.words()) == 2


# ── сорвавшийся `channel_touch` ──────────────────────────────────────────────
def test_tick_retries_a_failed_touch_on_the_term(tmp_path):
    """Цена ошибки: шлюз, чей канал сорвался при смене многочлена, остаётся с прежней точкой навсегда."""
    rig = make(tmp_path)
    rig.broken = {1}
    rig.sync(1, 2)
    rig.side.tick()
    assert rig.touched() == [1, 2, 1]
    rig.side.tick()
    rig.shift(QKEYS_RESEND_S - 1)
    rig.side.tick()
    assert rig.touched() == [1, 2, 1] and rig.holder(1 + GATEWAY_X0).said_at is None
    rig.broken = set()
    rig.shift(1)
    rig.side.tick()
    assert rig.touched() == [1, 2, 1, 1] and rig.holder(1 + GATEWAY_X0).said_at == rig.clock.moment()
    rig.shift(QKEYS_RESEND_S * 2)
    rig.side.tick()
    assert rig.touched() == [1, 2, 1, 1]


def test_said_or_confirmed_holders_are_not_touched_by_the_tick(tmp_path):
    rig = make(tmp_path)
    rig.broken = {1}
    rig.sync(1, 2)
    rig.snap(1)
    rig.shift(QKEYS_RESEND_S * 2)
    rig.side.tick()
    assert rig.touched() == [1, 2], "подтверждённому или сказанному слоту смена документа повторена"


def test_tick_survives_the_neighbours_but_not_the_base(tmp_path, caplog):
    """Цена ошибки: сбой соседа роняет такт кворума; отказ базы проглочен — сказанное не записано."""
    rig = make(tmp_path)
    rig.broken = {1}
    rig.say(RuntimeError("DUMMY"))
    rig.sync(1, 2)
    rig.side.tick()
    assert codes(caplog).count("qkeys_touch") == 2 and codes(caplog).count("qkeys_say") == 1
    rig.keys.box_error = True
    rig.side.tick()
    rig.keys.box_error = False
    rig.broken = set()
    rig.state.fail_put = True
    rig.shift(QKEYS_RESEND_S)
    with pytest.raises(sqlite3.OperationalError):
        rig.side.tick()
    rig.state.fail_put = False
    rig.say(True)
    rig.shift(QKEYS_RESEND_S)
    rig.side.tick()
    assert rig.holder(RESERVE_X).said_at is not None and rig.holder(1 + GATEWAY_X0).said_at is not None
