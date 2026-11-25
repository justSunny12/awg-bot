"""Лидер кворума гостя: шаг старта — ограждение с ожиданием состава и случаи, когда его нет."""
from __future__ import annotations

from awgbot.agent.reserve.fsm.views import Fenced
from awgbot.agent.reserve.quorum.model import Armed

from ._make import make


def test_epoch_zero_starts_fenced_and_waits_for_the_set(tmp_path):
    """Цена ошибки: гость без состава пишет в журнал, пока о нём никто не голосует."""
    rig = make(tmp_path, epoch=0)
    assert rig.data().fenced == Fenced(since=rig.clock.moment(), told=False, start=True, hold=True)
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_start")]
    assert rig.side.phase() == "waiting"


def test_a_guest_holding_the_epoch_by_decision_starts_with_the_write_right(tmp_path):
    """Цена ошибки: гость, которому переезд отдал эпоху, после запуска не может записать ни одного решения."""
    rig = make(tmp_path)
    assert rig.rules() == [] and rig.roles == []
    assert rig.state() == "off" and rig.data().fenced is None


def test_a_journal_held_by_the_other_side_takes_no_fence(tmp_path):
    """Цена ошибки: журналу, где держатель не гость, пишется роль ограждения, которую он не принимает."""
    rig = make(tmp_path, holder="peer", role="following")
    assert rig.rules() == [] and rig.roles == [] and rig.data().fenced is None


def test_a_mark_of_this_epoch_brings_the_start_fence_back(tmp_path):
    """Цена ошибки: вооружённый гость после перезапуска пишет без единого голоса."""
    rig = make(tmp_path).word()
    rig.see("a", "a1")
    at = rig.clock.moment()
    rig.side.tick()
    assert rig.data().armed == Armed(e=1, at=at)
    rig.restart()
    assert rig.rules()[-1] == "T35" and rig.roles == [("fenced", "fence_start")]
    fenced = rig.data().fenced
    assert fenced is not None and fenced.start and fenced.hold


def test_a_mark_of_another_epoch_does_not_fence_at_start(tmp_path):
    """Цена ошибки: новая эпоха по решению ограждается отметкой прежней."""
    rig = make(tmp_path).word()
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.data().armed is not None
    rig.journal(epoch=2)
    rig.restart()
    assert "T35" not in rig.rules() and rig.roles == [] and rig.data().fenced is None


def test_a_fenced_journal_role_keeps_the_start_fence(tmp_path):
    """Цена ошибки: ограждённый журнал гостя остаётся без носителя ограждения в строке кворума."""
    rig = make(tmp_path, role="fenced")
    fenced = rig.data().fenced
    assert rig.rules() == ["T35"] and fenced is not None and fenced.hold and fenced.start


def test_a_foreign_webhook_keeps_the_start_fence(tmp_path):
    """Цена ошибки: гость, чей адрес приёма не у него, стартует с правом записи."""
    rig = make(tmp_path, hook_foreign=True)
    fenced = rig.data().fenced
    assert rig.rules() == ["T35"] and fenced is not None and fenced.hold and fenced.start


def test_a_second_start_over_the_hold_writes_no_role(tmp_path):
    """Цена ошибки: каждый перезапуск в ожидании состава пишет журналу ещё одну роль."""
    rig = make(tmp_path, epoch=0)
    was = rig.data().fenced
    rig.shift(5)
    rig.restart()
    assert rig.rules() == ["T35"] and rig.roles == [("fenced", "fence_start")] and rig.data().fenced == was


def test_a_start_over_a_told_fence_keeps_its_moment_and_word(tmp_path):
    """Цена ошибки: перезапуск стирает сказанный эпизод ограждения, и о возврате кворума не скажут."""
    rig = make(tmp_path, epoch=0).lead().lose()
    was = rig.data().fenced
    assert was is not None and was.told and not was.start and not was.hold
    rig.shift(5)
    rig.restart()
    assert rig.data().fenced == Fenced(since=was.since, told=True, start=True, hold=True)
