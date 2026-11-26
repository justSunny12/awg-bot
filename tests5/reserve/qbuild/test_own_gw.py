"""Канал конфигурации своих шлюзов словам кворума о клоне (`SlotsGw`): вид и тело слова, отказ службы слотов — «не на
связи» без строки, прочий сбой — `False` и строка раз на эпизод."""
from __future__ import annotations

import logging
from typing import Any

import pytest

from awgbot.agent.reserve.quorum.own_gw import LOG_FAILED, SlotsGw
from awgbot.agent.slots import api as slots_api
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QAsk, QTake
from tests5.kit import fake
from tests5.reserve.qbuild._units import LOGGER, lines

ASK = QAsk(l="a", g=1, e=4, n=7)


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def boom(*args: Any, **kw: Any) -> bool:
    raise RuntimeError("DUMMY")


def test_a_word_goes_by_its_kind_with_the_encoded_body(caplog):
    """Цена ошибки: шлюз получает слово не того вида либо тело не по словарю — опрос о клоне без ответов."""
    slots = fake(slots_api.Api)
    slots.answer("say", True)
    gw = SlotsGw(slots)
    take = QTake(l="a", e=4, n=8, how="vote")
    assert gw.say(2, ASK) is True and gw.say(1, take) is True
    assert [(c["slot"], c["kind"], dict(c["body"])) for c in slots.calls_of("say")] == [
        (2, "qask", words.encode(ASK)), (1, "qtake", words.encode(take))]
    slots.reset("say").answer("say", False)
    assert gw.say(2, ASK) is False, "шлюз не на связи"
    assert lines(caplog, LOG_FAILED) == []


def test_alive_is_the_channel_of_the_slot(caplog):
    slots = fake(slots_api.Api)
    slots.answer_with("channel_alive", lambda slot: slot == 1)
    gw = SlotsGw(slots)
    assert gw.alive(1) is True and gw.alive(2) is False
    assert lines(caplog, LOG_FAILED) == []


def test_a_refusal_of_the_slots_service_is_not_on_the_channel_without_a_line(caplog):
    """Цена ошибки: слот удалён посреди опроса — исключение обрывает цикл шагов стороны до сверки."""
    slots = fake(slots_api.Api)
    slots.refuse("say", "invalid", {"path": "kind", "why": "family"})
    slots.refuse("channel_alive", "failed", {"why": "no_slot"})
    gw = SlotsGw(slots)
    assert gw.say(9, ASK) is False and gw.alive(9) is False
    assert lines(caplog, LOG_FAILED) == []


def test_another_failure_is_false_and_one_line_per_episode(caplog):
    """Цена ошибки: сбой службы слотов каждый круг пишет строку — журнал забит; либо не пишет ни одной."""
    slots = fake(slots_api.Api)
    slots.answer_with("say", boom)
    slots.answer("channel_alive", True)
    gw = SlotsGw(slots)
    assert gw.say(2, ASK) is False and gw.say(1, ASK) is False
    assert lines(caplog, LOG_FAILED) == [(LOG_FAILED, "say", 2, "RuntimeError"), (LOG_FAILED, "say", 1, "RuntimeError")]
    assert gw.alive(2) is True
    assert gw.say(2, ASK) is False
    assert len(lines(caplog, LOG_FAILED)) == 2, "успех другой операции эпизода не закрывает"
    slots.reset("say").answer("say", True)
    assert gw.say(2, ASK) is True
    slots.reset("say").answer_with("say", boom)
    assert gw.say(2, ASK) is False
    assert len(lines(caplog, LOG_FAILED)) == 3, "после успеха — новый эпизод"
    assert "DUMMY" not in caplog.text


def test_a_failing_alive_has_its_own_episode(caplog):
    slots = fake(slots_api.Api)
    slots.answer_with("channel_alive", boom)
    gw = SlotsGw(slots)
    assert gw.alive(1) is False and gw.alive(2) is False and gw.alive(1) is False
    assert lines(caplog, LOG_FAILED) == [(LOG_FAILED, "alive", 1, "RuntimeError"), (LOG_FAILED, "alive", 2, "RuntimeError")]


def test_one_failing_slot_beside_a_working_one_is_one_line(caplog):
    """Цена ошибки: слот 1 падает каждым кругом, слот 2 проходит — его успех закрывал бы эпизод, и строка шла бы
    каждым кругом."""
    slots = fake(slots_api.Api)
    broken = {1}
    slots.answer_with("say", lambda slot, kind, body: boom() if slot in broken else True)
    gw = SlotsGw(slots)
    for _ in range(3):
        assert gw.say(1, ASK) is False and gw.say(2, ASK) is True
    assert lines(caplog, LOG_FAILED) == [(LOG_FAILED, "say", 1, "RuntimeError")]
    broken.clear()
    assert gw.say(1, ASK) is True, "успех слота 1 закрыл его эпизод"
    broken.add(1)
    assert gw.say(1, ASK) is False
    assert len(lines(caplog, LOG_FAILED)) == 2
