"""Сторона лидера кворума: должный шаг машины снят сменой фактов — и не снят, пока смысл у него есть.

Цена ошибки: шаг, потерявший смысл, после починки доходит до автомата (лишнее ограждение, лишнее «вернулся») либо
держит нулевой срок без конца; шаг со смыслом теряется, и исход отличается от исхода без отказа.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.quorum.words import QMemOk

from ._make import FENCED, T, UNFENCED
from .test_lead_side_owed import mend, owed_fence, owed_unfence


def test_unpairing_drops_an_owed_fence(tmp_path):
    rig = owed_fence(tmp_path, "send")
    rig.unpair()
    mend(rig)
    rig.side.tick()
    assert rig.state() == "off" and rig.side.role() is None and rig.side.wait_s() is None
    assert rig.roles == []


def test_leaving_drops_an_owed_fence_and_the_return_starts_the_term_anew(tmp_path):
    """Цена ошибки: вернувшийся сервер огорожен шагом, взятым до отъезда."""
    rig = owed_fence(tmp_path, "send")
    rig.put("out", state="away")
    mend(rig)
    rig.side.due()
    assert rig.side.role() == "follow" and rig.side.wait_s() is None
    rig.side.tick()
    rig.shift(100)
    rig.put("out", state="home")
    rig.side.tick()
    assert rig.state() == "leading" and rig.side.role() == "lead"
    assert rig.side.wait_s() == T.down_s, "срок лишения — от возврата"
    assert rig.roles == []


def test_a_journal_fenced_for_its_own_reason_drops_an_owed_fence(tmp_path):
    """Цена ошибки: журнал, огороженный своей причиной, получает поверх ограждение кворума."""
    rig = owed_fence(tmp_path, "send")
    rig.put("jrn_meta", role="fenced", fence=("code",))
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.role() == "fenced" and rig.side.wait_s() is None
    mend(rig)
    rig.side.tick()
    assert rig.state() == "leading" and rig.roles == [] and "T28" not in rig.rules()
    rig.put("jrn_meta", role="holder", fence=())
    rig.side.tick()
    assert rig.side.role() == "lead" and rig.side.wait_s() == T.down_s


def test_a_single_voter_left_drops_an_owed_fence(tmp_path):
    """Цена ошибки: сервер, у которого остался один голосующий, огорожен шагом прежнего состава."""
    rig = owed_fence(tmp_path, "send")
    rig.gateways()
    rig.qk = None
    with pytest.raises(RuntimeError):
        rig.side.tick()
    mine = rig.data().mine
    assert mine is not None and mine.members == ("a", "b"), "шаги состава прошли до отказа события"
    assert rig.side.word_in(QMemOk(mine.l, mine.g))
    assert rig.side.role() == "lead" and rig.side.wait_s() is None
    mend(rig)
    rig.side.tick()
    assert rig.state() == "leading" and rig.roles == []


def test_an_adopted_epoch_drops_an_owed_fence(tmp_path):
    """Цена ошибки: принявший чужую эпоху сервер говорит ещё и «без кворума»."""
    rig = owed_fence(tmp_path, "send")
    reply = rig.see("b", e=rig.jrn.epoch + 1)[0]
    assert reply is not None and reply.r == "fenced"
    assert rig.data().adopted is not None and rig.side.wait_s() is None
    mend(rig)
    rig.side.tick()
    assert rig.told(FENCED) == []


def test_the_reverse_step_drops_an_owed_fence(tmp_path):
    """Кворум вернулся и продержался срок возврата, пока событие лишения не проходило: автомат лишения не видел,
    говорить ему нечего. Цена ошибки: после починки пара «огорожен — вернулся» о том, чего в строке не было."""
    rig = owed_fence(tmp_path, "send")
    for _ in range(3):
        rig.see(*rig.voters())
        with pytest.raises(RuntimeError):
            rig.side.due()
        assert rig.side.role() == "fenced" and rig.side.wait_s() == 0
        rig.shift(10)
        assert rig.side.role() == "fenced" and rig.side.wait_s() == 0
    rig.see(*rig.voters())
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.role() == "lead" and rig.side.wait_s() == T.yes_window_s
    mend(rig)
    rig.side.due()
    rig.side.tick()
    assert rig.state() == "leading" and rig.roles == []
    assert rig.told(FENCED) == [] and "T28" not in rig.rules()


def test_a_quorum_back_before_the_unfence_term_keeps_an_owed_fence(tmp_path):
    """Цена ошибки: вернувшийся на миг кворум отменяет лишение, которого машина уже не повторит до нового срока."""
    rig = owed_fence(tmp_path, "send")
    rig.shift(1)
    rig.see(*rig.voters())
    rig.shift(1)
    mend(rig)
    rig.side.due()
    said = rig.told(FENCED)
    assert rig.state() == "fenced" and len(said) == 1
    assert (said[0].fields["yes"], said[0].fields["voters"]) == (3, 3), "повтор несёт счёт момента повтора"
    for _ in range(3):
        rig.shift(10)
        rig.see(*rig.voters())
        rig.side.due()
    assert rig.state() == "leading", "исход — как без отказа"
    assert rig.roles == [("fenced", "fence_quorum"), ("holder", "unfence_quorum")]
    assert len(rig.told(UNFENCED)) == 1


def test_write_right_given_past_the_rule_keeps_an_owed_unfence(tmp_path):
    """Ограждение кворума в строке стоит — возврат всё ещё должен. Цена ошибки: строка остаётся огороженной при
    праве записи по журналу, пока кворум не продержится срок возврата заново."""
    rig = owed_unfence(tmp_path, "send")
    rig.put("jrn_meta", role="holder", holder="self", fence=())
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.role() == "fenced" and rig.side.wait_s() == 0
    mend(rig)
    rig.side.due()
    assert rig.state() == "leading" and rig.rules()[-1] == "T29a" and len(rig.told(UNFENCED)) == 1


def test_an_adopted_epoch_drops_an_owed_unfence(tmp_path):
    """Цена ошибки: принявший чужую эпоху сервер держит нулевой срок ради возврата, которого правило не даст."""
    rig = owed_unfence(tmp_path, "send")
    reply = rig.see("b", e=rig.jrn.epoch + 1)[0]
    assert reply is not None and reply.r == "fenced"
    assert rig.data().adopted is not None and rig.side.wait_s() is None
    mend(rig)
    rig.side.tick()
    assert rig.told(UNFENCED) == []


def test_the_reverse_step_drops_an_owed_unfence(tmp_path):
    """Кворум пропал на срок лишения, пока событие возврата не проходило. Цена ошибки: после починки право записи
    возвращено серверу без кворума."""
    rig = owed_unfence(tmp_path, "send")
    rig.shift(T.yes_window_s)
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.role() == "fenced" and rig.side.wait_s() == 0
    rig.shift(T.down_s)
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.role() == "fenced" and rig.side.wait_s() is None
    mend(rig)
    rig.side.tick()
    assert rig.state() == "fenced" and rig.told(UNFENCED) == [] and len(rig.told(FENCED)) == 1
    assert rig.roles == [("fenced", "fence_quorum")]


def test_a_restart_under_an_owed_fence_fences_by_the_start(tmp_path):
    """Долг — память процесса. Цена ошибки: после перезапуска остаётся окно без ограждения либо лишение говорится
    шагом прежнего процесса."""
    rig = owed_fence(tmp_path, "send")
    mend(rig)
    rig.restart()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_start")]
    rig.side.tick()
    assert rig.side.wait_s() != 0 and "T28" not in rig.rules()
