"""Счёт «да» хозяину словом `qcount`: шаг такта, только когда счёт сменился; сбой слова такт не роняет.

Цена ошибки: карточка хозяина показывает счёт, которого уже нет; слово о счёте идёт каждым тактом и забивает канал;
запись в канал держит ответы на пробы, и линия теряет клон из виду.
"""
from __future__ import annotations

import logging
import threading

import pytest

from ._make import GATE_S, LOGGER, MEMBERS, T, codes, make

FAILED = "guest_qcount_failed"


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def test_before_the_host_word_nothing_is_said(tmp_path):
    """Цена ошибки: гость без состава говорит хозяину «ноль голосов» вместо «не узнать»."""
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.counts == [] and rig.side.count() is None


def test_a_set_without_probes_is_said_once(tmp_path):
    """Цена ошибки: один и тот же счёт идёт хозяину каждым тактом."""
    rig = make(tmp_path).word()
    rig.side.tick()
    assert rig.counts == [(0, 3, 2)] and rig.side.count() == (0, 3, 2)
    rig.side.tick()
    assert rig.counts == [(0, 3, 2)]


def test_a_yes_and_its_expiry_are_said(tmp_path):
    """Цена ошибки: хозяин не узнаёт, что голос пришёл либо что его окно истекло."""
    rig = make(tmp_path).word()
    rig.side.tick()
    rig.see("a")
    rig.side.tick()
    assert rig.counts[-1] == (1, 3, 2)
    rig.shift(T.yes_window_s + 1)
    rig.side.tick()
    assert rig.counts == [(0, 3, 2), (1, 3, 2), (0, 3, 2)]


def test_the_voters_and_the_threshold_follow_the_set(tmp_path):
    """Цена ошибки: порог в карточке хозяина считается не от действующего состава."""
    rig = make(tmp_path).word(members=MEMBERS + ("a3",))
    rig.side.tick()
    assert rig.counts == [(0, 4, 3)]


def test_a_dropped_set_says_nothing_and_its_return_with_the_same_count_too(tmp_path):
    """Цена ошибки: снятый состав уходит хозяину нулём голосов, а возврат — повтором уже сказанного."""
    rig = make(tmp_path).word()
    rig.side.tick()
    rig.word(None)
    rig.side.tick()
    assert rig.counts == [(0, 3, 2)] and rig.side.count() is None
    rig.word()
    rig.side.tick()
    assert rig.counts == [(0, 3, 2)]


@pytest.mark.parametrize("error", [ConnectionError("DUMMY"), RuntimeError("DUMMY")])
def test_a_failed_word_is_repeated_every_tick_and_named_once(tmp_path, caplog, error):
    """Цена ошибки: нет связи с хозяином — такт падает, либо счёт так и не доходит после её возврата."""
    rig = make(tmp_path).word()
    rig.count_fail = error
    for _ in range(3):
        rig.side.tick()
    assert rig.counts == [(0, 3, 2)] * 3 and codes(caplog).count(FAILED) == 1
    rig.count_fail = None
    rig.side.tick()
    assert len(rig.counts) == 4
    rig.side.tick()
    assert len(rig.counts) == 4, "после удачи без смены счёта слова нет"
    assert codes(caplog).count(FAILED) == 1


def test_a_failure_after_a_success_is_a_new_episode(tmp_path, caplog):
    """Цена ошибки: второй обрыв связи с хозяином в журнале не виден."""
    rig = make(tmp_path).word()
    rig.count_fail = ConnectionError("DUMMY")
    rig.side.tick()
    rig.count_fail = None
    rig.side.tick()
    rig.see("a")
    rig.count_fail = ConnectionError("DUMMY")
    rig.side.tick()
    assert codes(caplog).count(FAILED) == 2 and rig.counts[-1] == (1, 3, 2)


def test_a_failed_machine_step_does_not_cancel_the_count(tmp_path, caplog):
    """Цена ошибки: сбой писателя роли прячет от хозяина счёт, который он и должен увидеть."""
    rig = make(tmp_path, epoch=0).word()
    rig.see("a", "a1")
    rig.role_fail = True
    rig.side.tick()
    assert "guest_lead_failed" in codes(caplog), "шаг машины лидера в этом такте не сорвался"
    assert rig.counts == [(2, 3, 2)]


def test_a_word_stuck_in_the_channel_does_not_hold_the_probes(tmp_path):
    """Цена ошибки: пока канал хозяина стоит, голосующие не получают ответов и считают клон пропавшим."""
    rig = make(tmp_path).word()
    rig.count_gate = threading.Event()
    ticked, probed = threading.Event(), threading.Event()
    replies: list[object] = []

    def tick() -> None:
        rig.side.tick()
        ticked.set()

    def probe() -> None:
        replies.extend(rig.see("a"))
        probed.set()

    first = threading.Thread(target=tick, daemon=True)
    first.start()
    try:
        assert rig.count_inside.wait(GATE_S), "такт не дошёл до слова хозяину"
        second = threading.Thread(target=probe, daemon=True)
        second.start()
        assert probed.wait(GATE_S), "проба стоит за словом хозяину"
        assert not ticked.is_set() and replies and replies[0] is not None
    finally:
        rig.count_gate.set()
    first.join(GATE_S)
    assert ticked.is_set()


def test_the_count_read_knows_nothing_without_a_set(tmp_path):
    """Цена ошибки: карточка показывает «0 из 0» там, где счёта нет."""
    rig = make(tmp_path)
    assert rig.side.count() is None
    rig.word()
    rig.see("a", "a1")
    assert rig.side.count() == (2, 3, 2)
    rig.word(None)
    assert rig.side.count() is None
