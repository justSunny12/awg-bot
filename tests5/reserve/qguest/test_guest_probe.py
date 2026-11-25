"""Лидер кворума гостя: проба голосующего, эпоха больше моей — автомату гостя и своей строке, уступка."""
from __future__ import annotations

import logging

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.guest.inside.model import EpochSeen
from awgbot.agent.reserve.quorum.model import EPOCH_SPAN, ProbeEpoch
from awgbot.agent.wire.quorum.probe import Probe, ProbeInfo

from ._make import KEY, LOGGER, WB, codes, make


def _following(rig) -> list[tuple[str, str]]:
    return [r for r in rig.roles if r[0] == "following"]


def test_a_foreign_line_and_a_node_out_of_the_set_get_no_reply(tmp_path):
    """Цена ошибки: гость отвечает и считает голоса узлов, которые о нём не голосуют."""
    rig = make(tmp_path, epoch=0).word()
    assert rig.side.probe_in(Probe("b", 1, "b1", 0, "see", 1)) is None
    assert rig.see("a9", "b") == [None, None]
    (reply,) = rig.see("a")
    assert reply is not None and (reply.y, reply.v, reply.e, reply.r) == (1, 3, 0, "fenced")
    assert reply.i == ProbeInfo(), "без шва справки ответ её не несёт"


def test_with_the_open_tail_the_epoch_goes_to_the_guest_machine_only(tmp_path, caplog):
    """Цена ошибки: уступка эпохи затирает номера хвоста, ещё не перенесённого из открытия."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0, open_tail=True).lead()
    (reply,) = rig.see("a", e=3)
    assert rig.yields == [EpochSeen(e=3, who="a")]
    assert reply is not None and reply.e == 0 and rig.data().adopted is None and _following(rig) == []
    rig.see("a", e=3)
    rig.see("a1", e=3)
    assert codes(caplog).count("adopt_refused") == 1 and len(rig.yields) == 3


def test_a_higher_epoch_is_told_to_the_guest_first_and_then_adopted(tmp_path):
    """Цена ошибки: гость уступает эпоху, не дав своему автомату перенести хвост и уступить журнал."""
    rig = make(tmp_path, epoch=0).lead()
    n = len(rig.sent)
    (reply,) = rig.see("a1", e=3)
    assert rig.sent[n:] == [("guest", Event(WB, EpochSeen(e=3, who="a1"))),
                            (KEY, Event(WB, ProbeEpoch(e=3, who="a1", guest=True)))]
    assert rig.rules()[-1] == "T37a" and rig.roles[-1] == ("following", "adopt")
    adopted = rig.data().adopted
    assert adopted is not None and adopted.e == 3 and adopted.who == "a1"
    assert reply is not None and reply.e == 3 and reply.r == "fenced"


def test_an_epoch_is_adopted_from_the_off_state(tmp_path):
    """Цена ошибки: гость, не знавший ограждения, не уступает вернувшейся основе."""
    rig = make(tmp_path).word()
    (reply,) = rig.see("a", e=5)
    assert rig.rules() == ["T37c"] and rig.state() == "off" and rig.roles == [("following", "adopt")]
    assert reply is not None and reply.e == 5 and reply.r == "fenced"


def test_an_epoch_is_adopted_under_the_start_fence(tmp_path):
    """Цена ошибки: ограждённый стартом гость держится за эпоху, которую основа уже подняла."""
    rig = make(tmp_path, epoch=0).word()
    rig.see("a", e=2)
    adopted = rig.data().adopted
    assert rig.rules()[-1] == "T37a" and adopted is not None and adopted.e == 2 and rig.data().fenced is None


def test_an_epoch_too_far_is_not_adopted(tmp_path, caplog):
    """Цена ошибки: одна испорченная проба уводит эпоху гостя в недостижимое число."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).lead()
    (reply,) = rig.see("a", e=EPOCH_SPAN + 1)
    assert rig.data().adopted is None and _following(rig) == []
    assert reply is not None and reply.e == 0 and codes(caplog).count("adopt_refused") == 1


def test_without_the_guest_machine_answer_the_epoch_is_not_adopted(tmp_path, caplog):
    """Цена ошибки: гость уступает эпоху, хотя его автомат о ней не узнал, — хвост и журнал остаются как были."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).lead()
    rig.yield_fail = True
    replies = rig.see("a", e=3) + rig.see("a1", e=3) + rig.see("a", e=3)
    assert all(r is not None and r.e == 0 for r in replies)
    assert WB not in rig.kinds(KEY) and rig.data().adopted is None
    assert codes(caplog).count("guest_yield_failed") == 1 and "adopt_refused" not in codes(caplog)
    rig.yield_fail = False
    (reply,) = rig.see("a", e=3)
    adopted = rig.data().adopted
    assert adopted is not None and adopted.e == 3 and reply is not None and reply.e == 3


def test_a_probe_under_the_journal_epoch_is_not_told_to_the_guest_machine(tmp_path, caplog):
    """Цена ошибки: гость, только что поднявший эпоху по решению, видит её же в пробе как чужую и уступает."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path).word()
    rig.journal(epoch=2)                          # эпоха выросла по решению, машина ещё сверена под прежней
    n = len(rig.sent)
    (reply,) = rig.see("a", e=2)
    assert reply is not None
    assert rig.yields == [] and rig.sent[n:] == [] and WB not in rig.kinds(KEY)
    assert rig.data().adopted is None and _following(rig) == [] and rig.jrn.holder == "self"
    assert "adopt_refused" not in codes(caplog) and "guest_yield_failed" not in codes(caplog)


def test_a_probe_above_the_journal_epoch_still_goes_to_the_guest_machine(tmp_path):
    """Цена ошибки: при машине, отставшей от журнала, гость перестаёт уступать и настоящей чужой эпохе."""
    rig = make(tmp_path).word()
    rig.journal(epoch=2)
    n = len(rig.sent)
    (reply,) = rig.see("a", e=3)
    assert rig.yields == [EpochSeen(e=3, who="a")]
    assert rig.sent[n:] == [("guest", Event(WB, EpochSeen(e=3, who="a"))),
                            (KEY, Event(WB, ProbeEpoch(e=3, who="a", guest=True)))]
    adopted = rig.data().adopted
    assert adopted is not None and adopted.e == 3 and reply is not None and reply.e == 3


def test_without_the_journal_epoch_the_probe_epoch_is_not_adopted(tmp_path, caplog, monkeypatch):
    """Цена ошибки: не узнав своей эпохи, гость уступает пробе либо роняет ответчик."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path).word()

    def boom(*args, **kw):
        raise RuntimeError("DUMMY")

    with monkeypatch.context() as m:
        m.setattr(rig.engine, "view", boom)
        replies = rig.see("a", e=3) + rig.see("a1", e=3)
    assert all(r is not None and r.e == 1 for r in replies)
    assert rig.yields == [] and WB not in rig.kinds(KEY) and rig.data().adopted is None
    assert codes(caplog).count("guest_yield_failed") == 1 and "adopt_refused" not in codes(caplog)


def test_after_the_adoption_a_majority_does_not_return_the_write_right(tmp_path, caplog):
    """Цена ошибки: уступивший гость сам возвращает себе запись по голосам — два держателя журнала."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).lead()
    rig.see("a", e=3)
    n = len(rig.roles)
    for _ in range(8):
        rig.see("a", "a1")
        rig.side.tick()
        rig.shift(10)
    assert rig.roles[n:] == [] and rig.jrn.holder == "peer" and rig.data().adopted is not None
    assert codes(caplog).count("adopt_wait") == 1


def test_the_takeover_rearm_forgets_the_adoption(tmp_path):
    """Цена ошибки: после возврата записи гостю рычагом кворум держит его уступившим."""
    rig = make(tmp_path, epoch=0).lead()
    rig.see("a", e=3)
    assert rig.data().adopted is not None
    rig.engine.send(KEY, Event("guest:takeover_rearm"))
    assert rig.rules()[-1] == "T45" and rig.data().adopted is None
