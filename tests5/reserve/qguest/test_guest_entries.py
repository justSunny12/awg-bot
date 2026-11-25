"""Лидер кворума гостя: замок входов и чтения мимо него, справка ответчика, пределы памяти об отказах."""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.reserve.quorum.lead_turn import TOLD_MAX
from awgbot.agent.reserve.quorum.model import EPOCH_SPAN, INFO_EVERY_S
from awgbot.agent.traffic.model import Live
from awgbot.agent.wire.quorum.probe import ProbeInfo

from ._make import GATE_S, KEY, LOGGER, TL, codes, make


class _Traffic:
    """Шов справки ответчика: считает вызовы, по слову теста стоит до события теста."""

    def __init__(self) -> None:
        self.said = Live(online=2, flowing=True)
        self.calls = 0
        self.gate: threading.Event | None = None
        self.inside = threading.Event()

    def live(self) -> Live:
        self.calls += 1
        if self.gate is not None:
            self.inside.set()
            assert self.gate.wait(GATE_S), "событие теста не пришло"
        return self.said


class _Spy:
    """Замок входов с записью, какой поток его просил. Основной поток зовёт только чтения: попросило замок чтение —
    отказ сразу, без ожидания."""

    def __init__(self, lock, moved: threading.Event) -> None:
        self.lock, self.moved = lock, moved
        self.asked: list[str] = []

    def __enter__(self) -> "_Spy":
        me = threading.current_thread()
        self.asked.append(me.name)
        self.moved.set()
        assert me is not threading.main_thread(), "чтение просит замок входов"
        self.lock.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.lock.release()


def _with_traffic(tmp_path, **kw):
    rig = make(tmp_path, **kw)
    traffic = _Traffic()
    rig.traffic = traffic
    rig.restart()
    return rig, traffic


def test_the_reply_carries_the_responder_info_not_fresher_than_the_period(tmp_path):
    """Цена ошибки: голосующие линии не видят, несёт ли гость пользователей, либо справка снимается на каждую пробу."""
    rig, traffic = _with_traffic(tmp_path, epoch=0)
    rig.word()
    at = rig.clock.moment()
    (reply,) = rig.see("a")
    assert reply is not None and reply.i == ProbeInfo(hs=2, flow=True, at=at)
    traffic.said = Live(online=5, flowing=False)
    rig.shift(INFO_EVERY_S - 1)
    (reply,) = rig.see("a")
    assert reply is not None and reply.i == ProbeInfo(hs=2, flow=True, at=at) and traffic.calls == 1
    rig.shift(1)
    at = rig.clock.moment()
    (reply,) = rig.see("a")
    assert reply is not None and reply.i == ProbeInfo(hs=5, flow=False, at=at) and traffic.calls == 2


ENTRIES = {
    "tick": lambda rig: rig.side.tick(),
    "due": lambda rig: rig.side.due(),
    "probe": lambda rig: rig.see("a1"),
    "word": lambda rig: rig.word(),
}


@pytest.mark.parametrize("entry", sorted(ENTRIES))
def test_an_entry_asks_for_the_entry_lock_and_the_reads_do_not(tmp_path, entry):
    """Цена ошибки: два входа меняют машину и строку вперемешку, либо чтение из чужой транзакции встаёт за входом."""
    rig, traffic = _with_traffic(tmp_path, epoch=0)
    rig.word()
    rig.see("a")
    rig.shift(INFO_EVERY_S)                  # следующая справка — свежая: первый вход встанет на шве вне транзакции
    moved, done = threading.Event(), threading.Event()
    spy = _Spy(rig.side._order, moved)
    rig.side._order = spy
    traffic.gate = threading.Event()
    first = threading.Thread(target=rig.side.tick, name="first", daemon=True)
    first.start()
    assert traffic.inside.wait(GATE_S), "такт не дошёл до шва справки"
    moved.clear()

    def run() -> None:
        try:
            ENTRIES[entry](rig)
        finally:
            done.set()
            moved.set()

    second = threading.Thread(target=run, name="second", daemon=True)
    second.start()
    assert moved.wait(GATE_S)
    assert spy.asked == ["first", "second"] and not done.is_set(), "второй вход прошёл мимо замка входов"
    before = rig.kinds(KEY).count(TL)
    assert rig.side.phase() == "voting" and rig.side.st_part() is not None
    rig.side.wait_s()
    assert spy.asked == ["first", "second"]
    traffic.gate.set()
    first.join(GATE_S)
    second.join(GATE_S)
    assert done.is_set() and not first.is_alive() and rig.kinds(KEY).count(TL) > before


def test_the_refused_epochs_are_remembered_within_the_limit(tmp_path, caplog):
    """Цена ошибки: память об отказах принятия эпохи растёт без предела либо забывает названное раньше срока."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).lead()
    far = EPOCH_SPAN + 1
    for k in range(TOLD_MAX + 1):
        rig.see("a", e=far + k)
    rig.see("a", e=far + TOLD_MAX)
    assert codes(caplog).count("adopt_refused") == TOLD_MAX + 1
    rig.see("a", e=far)
    assert codes(caplog).count("adopt_refused") == TOLD_MAX + 2, "память переполнилась и очищена — отказ назван снова"


def test_the_unanswered_epochs_are_remembered_within_the_limit(tmp_path, caplog):
    """Цена ошибки: память об эпохах, на которые автомат гостя не ответил, растёт без предела."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).lead()
    rig.yield_fail = True
    for k in range(1, TOLD_MAX + 2):
        rig.see("a", e=k)
    rig.see("a", e=TOLD_MAX + 1)
    assert codes(caplog).count("guest_yield_failed") == TOLD_MAX + 1
    rig.see("a", e=1)
    assert codes(caplog).count("guest_yield_failed") == TOLD_MAX + 2, "память переполнилась и очищена"
