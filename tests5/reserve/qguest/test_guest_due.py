"""Лидер кворума гостя: сроки машины побудками и порядок входов."""
from __future__ import annotations

import threading

from awgbot.agent.reserve.fsm.views import Fenced

from ._make import GATE_S, KEY, T, TL, WB, make


def test_without_a_machine_there_is_nothing_to_wait_for(tmp_path):
    """Цена ошибки: оборот гостя без состава крутится вхолостую."""
    rig = make(tmp_path, epoch=0)
    assert rig.side.wait_s() is None
    rig.side.due()
    assert rig.rules() == ["T35"] and TL not in rig.kinds(KEY)


def test_after_a_majority_the_wait_is_within_the_yes_window(tmp_path):
    """Цена ошибки: оборот просыпает момент, когда кворума не стало."""
    rig = make(tmp_path, epoch=0).lead()
    wait = rig.side.wait_s()
    assert wait is not None and 0 < wait <= T.yes_window_s


def test_a_wake_before_the_deadline_does_nothing(tmp_path):
    """Цена ошибки: каждая побудка оборота — переход автомата и запись в базу."""
    rig = make(tmp_path, epoch=0).lead()
    rules, sent = rig.rules(), len(rig.sent)
    rig.shift(T.yes_window_s - 1)
    rig.side.due()
    assert rig.rules() == rules and len(rig.sent) == sent


def test_quorum_loss_fences_by_the_deadline_without_a_tick(tmp_path):
    """Цена ошибки: лишение ждёт такта, и гость пишет дольше, чем линии обещано цифрами."""
    rig = make(tmp_path, epoch=0).lead()
    rig.shift(T.yes_window_s)
    rig.side.due()
    assert rig.side.wait_s() == T.down_s
    rig.shift(T.down_s - 1)
    rig.side.due()
    assert rig.state() == "leading" and rig.data().fenced is None, "срок лишения ещё не пришёл"
    rig.shift(1)
    at = rig.clock.moment()
    rig.side.due()
    assert rig.state() == "fenced" and rig.roles[-1] == ("fenced", "fence_quorum")
    assert rig.data().fenced == Fenced(since=at, told=True, start=False, hold=False)


def test_the_unarmed_guest_has_no_loss_deadline(tmp_path):
    """Цена ошибки: побудка по сроку отнимает запись у гостя, державшего эпоху по решению."""
    rig = make(tmp_path).word()
    assert rig.side.wait_s() is None
    rig.see("a")
    for _ in range(6):
        rig.shift(10)
        rig.side.due()
    rig.side.tick()
    assert "T28" not in rig.rules() and rig.roles == [] and rig.state() == "off"


def test_a_tick_waits_for_the_probe_entry_while_the_reads_answer(tmp_path):
    """Цена ошибки: такт и проба меняют строку вперемешку, либо чтение из чужой транзакции встаёт за входом."""
    rig = make(tmp_path, epoch=0).lead()
    rig.gate = threading.Event()
    probed, begun, ticked = threading.Event(), threading.Event(), threading.Event()

    def probe() -> None:
        rig.see("a", e=4)
        probed.set()

    def tick() -> None:
        begun.set()
        rig.side.tick()
        ticked.set()

    first = threading.Thread(target=probe, daemon=True)
    first.start()
    assert rig.inside.wait(GATE_S), "проба не дошла до автомата гостя"
    before = rig.kinds(KEY).count(TL)
    second = threading.Thread(target=tick, daemon=True)
    second.start()
    assert begun.wait(GATE_S)
    assert rig.side.phase() == "voting" and rig.side.st_part() is not None
    assert not ticked.is_set() and rig.kinds(KEY).count(TL) == before
    rig.gate.set()
    assert probed.wait(GATE_S) and ticked.wait(GATE_S)
    kinds = rig.kinds(KEY)
    assert kinds.count(TL) == before + 1 and kinds[-2:] == [WB, TL], "такт прошёл не после входа пробы"
