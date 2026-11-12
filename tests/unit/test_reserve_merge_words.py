"""Слова срыва слияния возврата и строки о не вставших записях (`render/reserve/move`):
причина хранится кодом договора копий и данными — текст строится по коду, данные
(таблица, перечень таблиц) входят в слова, код наружу не выходит; запись прежнего вида
(строка) показывается как есть; строки о не вставших записях не несут «?», а
устройство и профиль различаются.

Цена ошибки: администратор видит в уведомлении код или пустую причину вместо слов;
профиль, уступивший аккаунт Telegram, назван устройством.
"""
from __future__ import annotations

import pytest

from awgbot.agent.backups.model import ORPHANS, PEER_FORMER, UNRULED
from awgbot.agent.kernel import state
from awgbot.domain.notices import reserve as rn
from awgbot.render.reserve import move

pytestmark = pytest.mark.unit

EVIL = "<b>Бета</b>"


def test_the_codes_in_the_words_are_the_codes_of_the_contract():
    """Текст — край и договора не импортирует: коды литералами, сверка — здесь."""
    assert move.merge_failure({"why": PEER_FORMER}) == state.PEER_FORMER
    assert move.merge_failure({"why": UNRULED, "table": "clients"}) != UNRULED
    assert move.merge_failure({"why": ORPHANS, "tables": ["devices"]}) != ORPHANS


@pytest.mark.parametrize("data, part", [
    ({"why": UNRULED, "table": "clients"}, "clients"),
    ({"why": ORPHANS, "tables": ["devices", "traffic_monthly"]}, "devices, traffic_monthly"),
])
def test_the_data_of_a_code_is_in_its_words(data, part):
    words = move.merge_failure(data)
    assert part in words and data["why"] not in words, words


def test_the_previous_kind_of_record_is_shown_as_it_is():
    assert move.merge_failure("DUMMY-old words") == "DUMMY-old words"
    assert move.merge_failure("") == ""


def test_an_unknown_code_is_not_lost():
    assert move.merge_failure({"why": "DUMMY-code"}) == "DUMMY-code"


@pytest.mark.parametrize("reason", [{"why": UNRULED, "table": EVIL}, EVIL])
def test_the_return_failure_escapes_the_words(reason):
    text = move.return_failed("Beta", reason)
    assert "<b>Бета</b>" not in text and "&lt;b&gt;" in text, text


@pytest.mark.parametrize("final", [False, True])
def test_the_return_failure_by_code_differs_only_in_the_reason(final):
    data = {"why": PEER_FORMER}
    assert move.return_failed("Beta", data, final=final) == move.return_failed("Beta", move.merge_failure(data),
                                                                                 final=final)


def test_the_lost_lines_carry_no_question_mark_and_tell_device_from_profile():
    lines = [move.lost_device("DUMMY-dev", "", "address", "Beta"), move.lost_device("DUMMY-dev", "A", "public_key", "Beta"),
             move.lost_orphan("DUMMY-tab", "", "Beta"), move.lost_profile("DUMMY-prof", "Beta")]
    assert not [x for x in lines if "?" in x], lines
    assert move.lost_device("DUMMY-dev", "", "address", "Beta") != move.lost_device("DUMMY-dev", "", "public_key", "Beta")
    assert "DUMMY-prof" in lines[3] and "DUMMY-prof" not in move.lost_device("DUMMY-dev", "", "address", "Beta")
    assert move.lost_device("DUMMY-dev", "A", "address", "Beta") != move.lost_device("DUMMY-dev", "", "address", "Beta")
    assert move.lost_orphan("DUMMY-tab", "A", "Beta") != move.lost_orphan("DUMMY-tab", "", "Beta")


def test_the_lost_lines_escape_names():
    for text in (move.lost_device(EVIL, EVIL, "address", EVIL), move.lost_profile(EVIL, EVIL),
                 move.lost_orphan(EVIL, EVIL, EVIL), move.lost_orphan(EVIL, "", EVIL)):
        assert "<b>Бета</b>" not in text and "&lt;b&gt;" in text, text


def test_the_old_names_give_the_same_objects():
    assert rn.merge_failure is move.merge_failure and rn.lost_profile is move.lost_profile
