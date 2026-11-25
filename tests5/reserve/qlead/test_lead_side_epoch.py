"""Сторона лидера кворума: принятая эпоха — проба с большей эпохой, следование, возврат словом второй стороны."""
from __future__ import annotations

import logging

from awgbot.agent.reserve.quorum.lead_side import LOG_REFUSED, LOG_WAIT
from awgbot.agent.reserve.quorum.model import EPOCH_SPAN
from awgbot.agent.wire.quorum.words import QState

from ._make import FENCED, LOGGER, T, UNFENCED, make


def lines(caplog, code: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == LOGGER and isinstance(r.args, tuple) and r.args[:1] == (code,)]


def adopted(tmp_path, ahead: int = 3):
    rig = make(tmp_path).lead()
    epoch = rig.jrn.epoch + ahead
    reply = rig.see("b", e=epoch)[0]
    return rig, epoch, reply


def test_a_probe_with_a_greater_epoch_is_adopted(tmp_path):
    """Цена ошибки: лидер пишет под эпохой, которую узлы уже отдали второй стороне."""
    rig, epoch, reply = adopted(tmp_path)
    assert rig.roles == [("following", "adopt")]
    got = rig.data().adopted
    assert got is not None and (got.e, got.who) == (epoch, "b")
    assert (rig.jrn.holder, rig.jrn.epoch) == ("peer", epoch)
    assert reply is not None and (reply.e, reply.r) == (epoch, "fenced"), "ответ — уже под новой эпохой"


def test_quorum_under_an_adopted_epoch_gives_no_write_right(tmp_path, caplog):
    """Цена ошибки: голоса «да» возвращают запись серверу, чьих пользователей уже несёт вторая сторона."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    rig, epoch, _ = adopted(tmp_path)
    for _ in range(8):
        rig.see(*rig.voters())
        rig.side.tick()
        rig.shift(10)
    assert rig.rules().count("T32") == 1 and len(lines(caplog, LOG_WAIT)) == 1
    assert rig.roles == [("following", "adopt")] and rig.jrn.role == "following"
    assert rig.data().adopt_told == epoch
    assert rig.see("b")[0].r == "fenced", "после своего шага возврата машина снова ограждена"


def test_an_epoch_too_far_is_refused_and_logged_once(tmp_path, caplog):
    """Цена ошибки: порченая проба с огромной эпохой навсегда лишает лидера записи."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    rig = make(tmp_path).lead()
    epoch = rig.jrn.epoch
    rules = rig.rules()
    for _ in range(3):
        reply = rig.see("b", e=epoch + EPOCH_SPAN + 1)[0]
        assert reply is not None and reply.e == epoch
    assert rig.rules() == rules and not rig.roles and rig.data().adopted is None
    assert len(lines(caplog, LOG_REFUSED)) == 1
    assert lines(caplog, LOG_REFUSED)[0].args[-1] == "far"


def test_an_epoch_in_a_move_is_refused_as_busy_once_per_epoch(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    rig = make(tmp_path).lead()
    epoch = rig.jrn.epoch
    rig.put("out", state="preparing")
    for e in (epoch + 1, epoch + 1, epoch + 2):
        assert rig.see("b", e=e)[0].e == epoch
    assert rig.data().adopted is None and not rig.roles
    assert [r.args[-1] for r in lines(caplog, LOG_REFUSED)] == ["busy", "busy"]


def test_the_peer_word_returns_the_epoch_and_quorum_returns_the_right(tmp_path):
    """Цена ошибки: после возврата эпохи словом лидер пишет без единого голоса — либо не пишет никогда."""
    rig, epoch, _ = adopted(tmp_path)
    assert rig.side.word_in(QState("a", epoch + 1, "peer", "holder"))
    assert rig.roles == [("following", "adopt"), ("fenced", "back")]
    assert (rig.jrn.holder, rig.jrn.epoch, rig.jrn.role) == ("self", epoch + 1, "fenced")
    assert rig.data().adopted is None and rig.data().granted == epoch + 1 and rig.state() == "fenced"
    for _ in range(T.unfence_s // 10 + 2):
        rig.see(*rig.voters())
        rig.side.tick()
        rig.shift(10)
    assert rig.roles[2:] == [("holder", "unfence_quorum")]
    assert rig.state() == "leading" and rig.jrn.role == "holder"
    assert rig.see("b")[0].r == "lead"


def test_the_peer_claim_by_word_is_adopted_and_the_status_is_said_anew(tmp_path):
    rig = make(tmp_path).lead()
    said = len(rig.session.calls_of("st_changed"))
    epoch = rig.jrn.epoch + 2
    assert rig.side.word_in(QState("a", epoch, "self", "holder"))
    assert rig.rules()[-1] == "T37b" and rig.roles == [("following", "adopt")]
    assert len(rig.session.calls_of("st_changed")) == said + 1
    assert rig.see("b")[0].r == "fenced"


def test_refusal_reason_counts_the_span_from_my_epoch(tmp_path, caplog):
    """Причина отказа в журнале — по своей эпохе: «далеко» — дальше `EPOCH_SPAN` от неё, а не от нуля."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    rig = make(tmp_path).lead()
    rig.put("jrn_meta", epoch=EPOCH_SPAN + 5)
    rig.side.tick()
    rig.put("out", state="preparing")
    assert rig.see("b", e=EPOCH_SPAN + 6)[0].e == EPOCH_SPAN + 5
    assert [r.args[-1] for r in lines(caplog, LOG_REFUSED)] == ["busy"]


def test_a_sound_return_of_the_epoch_is_not_told_as_a_loss(tmp_path):
    """Цена ошибки: каждый возврат эпохи словом — пара «без кворума — вернулся», хотя голосующие сервер видят."""
    rig, epoch, _ = adopted(tmp_path)
    assert rig.side.word_in(QState("a", epoch + 1, "peer", "holder"))
    for _ in range(T.unfence_s // 5 + 2):
        rig.see(*rig.voters())
        rig.side.tick()
        rig.shift(5)
    assert rig.state() == "leading" and rig.roles[-1] == ("holder", "unfence_quorum")
    assert not rig.told(FENCED) and not rig.told(UNFENCED)


def test_a_return_of_the_epoch_nobody_votes_for_is_told(tmp_path):
    rig, epoch, _ = adopted(tmp_path)
    assert rig.side.word_in(QState("a", epoch + 1, "peer", "holder"))
    rig.shift(T.yes_window_s + T.unfence_s - 1)
    rig.side.tick()
    assert not rig.told(FENCED)
    rig.shift(1)
    rig.side.tick()
    assert len(rig.told(FENCED)) == 1 and rig.state() == "fenced" and rig.data().fenced.told
