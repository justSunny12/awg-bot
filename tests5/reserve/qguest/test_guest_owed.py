"""Лидер кворума гостевого экземпляра: шаг машины, чьё событие автомату не прошло, остаётся должным.

Цена ошибки: после отказа писателя роли в срок лишения гость пишет без кворума ещё срок лишения; такт, проглотивший
отказ, оставляет повтор до следующего такта, а не до ближайшего оборота.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.reserve.quorum.sock_model import POLL_S

from ._make import FENCED, LOGGER, T, TL, UNFENCED, build, codes, lines, make


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def _term(rig):
    """Все замолчали сразу после проб: срок лишения пришёл, шага ещё не было."""
    rig.shift(T.yes_window_s)
    rig.side.due()
    rig.shift(T.down_s)


def _owed_fence(tmp_path, epoch=0):
    rig = make(tmp_path, epoch=epoch).lead()
    _term(rig)
    rig.role_fail = True
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.wait_s() == 0 and ("fenced", "fence_quorum") not in rig.roles
    return rig


def test_an_owed_fence_is_done_by_the_first_due_after_the_mend(tmp_path):
    rig = _owed_fence(tmp_path)
    assert rig.state() == "leading"
    assert rig.see("a2", w="uns")[0].r == "fenced"
    rig.shift(2)
    rig.role_fail = False
    rig.side.due()
    assert rig.state() == "fenced" and rig.roles[-1] == ("fenced", "fence_quorum")
    assert len(rig.told(FENCED)) == 1 and rig.side.wait_s() is None


def test_a_tick_that_swallowed_the_refusal_leaves_the_fence_owed(tmp_path, caplog):
    """Цена ошибки: такт глотает отказ, и вооружённый гость остаётся без ограждения до нового срока лишения."""
    rig = make(tmp_path).lead()
    assert rig.data().armed is not None
    _term(rig)
    rig.role_fail = True
    for _ in range(3):
        rig.side.tick()
        rig.shift(1)
    assert codes(caplog).count("guest_lead_failed") == 1, "отказ назван раз на эпизод"
    assert rig.side.wait_s() == 0 and rig.roles == []
    rig.role_fail = False
    rig.side.tick()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_quorum")]


def test_an_owed_unfence_is_done_by_the_first_due_after_the_mend(tmp_path):
    rig = make(tmp_path, epoch=0).lead().lose()
    for _ in range(3):
        rig.see("a", "a1")
        rig.side.due()
        rig.shift(10)
    rig.see("a", "a1")
    rig.role_fail = True
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.state() == "fenced" and rig.side.wait_s() == 0
    assert rig.see("a")[0].r == "fenced"
    rig.role_fail = False
    rig.side.due()
    assert rig.roles[-1] == ("holder", "unfence_quorum") and len(rig.told(UNFENCED)) == 1


def test_an_owed_start_fence_of_a_new_machine_is_retried_by_the_term(tmp_path):
    """Цена ошибки: машина, созданная заново, после отказа события ограждается только следующим тактом."""
    rig = make(tmp_path).lead()
    rig.word(None)
    rig.word()
    rig.send_fail.add(TL)
    rig.side.tick()
    assert rig.side.wait_s() == 0
    assert rig.see("a2", w="uns")[0].r == "fenced"
    assert not [r for r in rig.roles if r[1] == "fence_start"]
    with pytest.raises(RuntimeError):
        rig.side.due()
    rig.send_fail.clear()
    rig.side.due()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_start")]
    assert rig.rules()[-1] == "T26" and rig.side.wait_s() is None


def test_a_tie_is_never_owed(tmp_path):
    rig = make(tmp_path, epoch=0).word(members=("a", "b", "a1"))
    rig.see("a", "a1")
    rig.side.tick()
    rig.see("a")
    rig.see("a1", w="uns")
    rig.send_fail.add(TL)
    rig.side.tick()
    assert rig.data().tie is None and rig.side.wait_s() == T.yes_window_s
    rig.send_fail.clear()
    rig.side.tick()
    assert rig.data().tie is not None and rig.rules()[-1] == "T46s"


def test_an_epoch_held_by_decision_drops_an_owed_fence(tmp_path):
    """Цена ошибки: гость, получивший эпоху решением о переезде, огорожен шагом, взятым под прежней эпохой."""
    rig = _owed_fence(tmp_path, epoch=1)
    rig.journal(epoch=2)
    rig.side.due()
    assert rig.side.wait_s() is None
    assert rig.see("a2", w="uns", e=2)[0].r == "lead"
    rig.role_fail = False
    rig.side.tick()
    assert rig.roles == [] and rig.data().fenced is None


def test_a_machine_dropped_and_made_anew_owes_nothing(tmp_path):
    """Цена ошибки: новая машина огорожена лишением прежней — со словом «без кворума» вместо тихого старта."""
    rig = _owed_fence(tmp_path)
    rig.role_fail = False
    rig.word(None)
    assert rig.side.wait_s() is None
    rig.word()
    rig.side.tick()
    assert rig.rules()[-1] == "T26" and rig.roles[-1] == ("fenced", "fence_start")
    assert "T28" not in rig.rules()


@pytest.mark.parametrize("epoch", [0, 1])
def test_a_restart_under_an_owed_fence_fences_by_the_start(tmp_path, epoch):
    """Долг — память процесса. Цена ошибки: после перезапуска гость пишет без ограждения."""
    rig = _owed_fence(tmp_path, epoch=epoch)
    rig.role_fail = False
    rig.restart()
    assert rig.state() == "fenced" and rig.roles[-1] == ("fenced", "fence_start")
    assert rig.data().fenced.hold


def test_the_turns_pick_up_a_fence_owed_since_a_failed_tick(tmp_path, caplog):
    """Цена ошибки: после проглоченного тактом отказа оборот крутится без ожидания либо ждёт следующего такта."""
    rig = build(tmp_path, epoch=0).lead()
    rig.net.on_recv = lambda t: rig.shift(t) if t > 0 else None      # время идёт, пока шов ждёт пробу
    _term(rig)
    rig.role_fail = True
    rig.side.tick()
    assert rig.side.wait_s() == 0 and rig.state() == "leading"
    rig.net.mark()
    for _ in range(3):
        rig.turn()
    waits = rig.net.waits()
    assert waits.count(0) <= 1 and set(waits) <= {0, POLL_S} and waits.count(POLL_S) >= 2, waits
    failed = lines(caplog, "sock_turn")
    assert len(failed) == 1 and failed[0][1] == "due"
    rig.role_fail = False
    rig.turn()
    assert rig.state() == "fenced"
