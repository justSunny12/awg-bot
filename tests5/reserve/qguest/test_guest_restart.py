"""Лидер кворума гостя: перезапуск процесса на каждом состоянии — состав ждётся заново."""
from __future__ import annotations

from awgbot.agent.reserve.fsm.views import Fenced

from ._make import UNFENCED, make


def test_restart_while_waiting_keeps_the_fence_as_it_was(tmp_path):
    """Цена ошибки: перезапуск в ожидании состава начинает эпизод ограждения заново."""
    rig = make(tmp_path, epoch=0)
    was = rig.data().fenced
    rig.shift(5)
    rig.restart()
    assert rig.data().fenced == was and rig.roles == [("fenced", "fence_start")]
    assert rig.side.phase() == "waiting"


def test_restart_of_the_unarmed_guest_keeps_the_write_right(tmp_path):
    """Цена ошибки: перезапуск гостя сразу после переезда отнимает у него запись до голосов линии."""
    rig = make(tmp_path).word()
    rig.side.tick()
    rig.restart()
    assert rig.side.phase() == "waiting" and rig.data().fenced is None and rig.roles == []
    rig.word()
    rig.side.tick()
    assert rig.rules() == [] and rig.roles == [] and rig.side.phase() == "voting"


def test_restart_of_the_armed_guest_fences_until_the_first_majority(tmp_path):
    """Цена ошибки: перезапущенный гость пишет, не зная, видит ли его линия."""
    rig = make(tmp_path, epoch=0).lead()
    rig.restart()
    fenced = rig.data().fenced
    assert rig.rules()[-1] == "T35" and fenced is not None and fenced.hold and fenced.start
    rig.word()
    fenced = rig.data().fenced
    assert rig.rules()[-1] == "T36" and fenced is not None and not fenced.hold
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.rules()[-1] == "T29b" and rig.roles[-1] == ("holder", "unfence_start")


def test_restart_under_a_told_fence_keeps_the_episode_and_ends_it_aloud(tmp_path):
    """Цена ошибки: о лишении кворума сказано, а о возврате после перезапуска — нет."""
    rig = make(tmp_path, epoch=0).lead().lose()
    was = rig.data().fenced
    assert was is not None
    rig.restart()
    assert rig.data().fenced == Fenced(since=was.since, told=True, start=True, hold=True)
    rig.word()
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.rules()[-1] == "T29a" and rig.data().fenced is None and len(rig.told(UNFENCED)) == 1


def test_restart_after_the_adoption_stays_following(tmp_path):
    """Цена ошибки: перезапуск уступившего гостя пишет журналу ограждение, которое тот не принимает."""
    rig = make(tmp_path, epoch=0).lead()
    rig.see("a", e=3)
    roles = list(rig.roles)
    rig.restart()
    assert rig.rules().count("T35") == 1 and rig.roles == roles
    rig.word()
    assert [r.r for r in rig.see("a", "a1") if r is not None] == ["fenced", "fenced"]


def test_the_set_is_memory_of_the_process(tmp_path):
    """Цена ошибки: гость после перезапуска отвечает на пробы по составу, который хозяин мог сменить."""
    rig = make(tmp_path, epoch=0).lead()
    rig.restart()
    assert rig.side.st_part() is None and rig.side.phase() == "waiting"
    assert rig.see("a", "a1") == [None, None]
    rig.word()
    assert rig.see("a") != [None]
