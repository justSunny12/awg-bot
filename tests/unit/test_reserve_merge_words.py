"""Слова срыва слияния возврата и строки о не вставших записях (`render/reserve/move`):
причина хранится кодом договора копий и данными — текст строится по коду, ни код, ни
данные (таблица, перечень таблиц) в слова не входят: имена таблиц и колонок — в строке
журнала, где слияние отказало, код не из перечня — общими словами, а сама запись — в
журнал; запись прежнего вида (строка) показывается как есть; строки о не вставших
записях не несут «?», а устройство и профиль различаются.

Цена ошибки: администратор видит в уведомлении код, имена таблиц базы, словарь или
пустую причину вместо слов; подробность отказа не попадает ни в слова, ни в журнал;
профиль, уступивший аккаунт Telegram, назван устройством.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.backups.model import ORPHANS, PEER_FORMER, UNRULED
from awgbot.agent.kernel import state
from awgbot.domain.notices import reserve as rn
from awgbot.proto.errors import ApiError
from awgbot.render.reserve import move

pytestmark = pytest.mark.unit

EVIL = "<b>Бета</b>"


def test_the_codes_in_the_words_are_the_codes_of_the_contract():
    """Текст — край и договора не импортирует: коды литералами, сверка — здесь."""
    assert move.merge_failure({"why": PEER_FORMER}) == state.PEER_FORMER
    assert move.merge_failure({"why": UNRULED, "table": "clients"}) != UNRULED
    assert move.merge_failure({"why": ORPHANS, "tables": ["devices"]}) != ORPHANS


LOG = move.__name__                                             # журнал слов — по имени модуля
KNOWN = [{"why": PEER_FORMER}, {"why": UNRULED, "table": "client_quota"},
         {"why": ORPHANS, "tables": ["devices", "traffic_monthly"]}]
UNKNOWN = [{"why": "DUMMY-code", "table": "DUMMY-table"}, {"table": "DUMMY-table"}, {}]


@pytest.mark.parametrize("data", KNOWN)
def test_the_words_of_a_code_carry_no_names_of_the_base(data):
    got = move.merge_failure(data)
    assert got and data["why"] not in got, got
    for name in ("client_quota", "devices", "traffic_monthly", "{", "'"):
        assert name not in got, got
    same_data_other_table = {**data, "table": "DUMMY-other", "tables": ["DUMMY-other"]}
    assert move.merge_failure(same_data_other_table) == got, "слова зависят от имён таблиц"


def test_each_known_code_has_its_own_words_and_none_is_the_unknown_one():
    words = [move.merge_failure(d) for d in KNOWN] + [move.merge_failure(UNKNOWN[0])]
    assert len(set(words)) == len(words), words


def test_the_previous_kind_of_record_is_shown_as_it_is():
    assert move.merge_failure("DUMMY-old words") == "DUMMY-old words"
    assert move.merge_failure("") == ""


@pytest.mark.parametrize("data", UNKNOWN)
def test_an_unknown_code_is_said_generally_and_kept_whole_in_the_journal(data, caplog):
    general = move.merge_failure(UNKNOWN[0])
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=LOG):
        got = move.merge_failure(data)
    assert got == general, "у нераспознанной причины слова одни"
    assert got and "DUMMY" not in got and "{" not in got, got
    [rec] = [r for r in caplog.records if r.name == LOG]
    assert rec.levelno == logging.WARNING and repr(dict(data)) in rec.getMessage()


def test_a_known_code_writes_no_journal_line_at_the_words(caplog):
    """Имена таблиц и колонок в журнал пишет место отказа слияния; слова его не дублируют."""
    with caplog.at_level(logging.DEBUG, logger=LOG):
        for data in KNOWN:
            move.merge_failure(data)
    assert not [r for r in caplog.records if r.name == LOG]


def test_the_refusal_journal_carries_the_table_and_its_columns(monkeypatch):
    """Отказ слияния «колонки без правила»: в журнал возврата идёт отказ тела — с таблицей и
    колонками; в хранимой причине — код и таблица, в словах уведомления — ни того, ни другого."""
    from awgbot.agent.backups import _return
    from awgbot.agent.backups.merge import reserve as body
    from awgbot.agent.reserve.package import merge_ops

    def refuse(*_a, **_k):
        raise body.MergeError("DUMMY-words client_quota ['DUMMY_col']", UNRULED, {"table": "client_quota"})

    monkeypatch.setattr(body, "merge", refuse)
    with pytest.raises(ApiError) as e:
        _return.merge_return(None, "DUMMY-cur", "DUMMY-base", "DUMMY-rep", False, None)
    reason, said = merge_ops._merge_refusal(e.value)
    assert reason == {"why": UNRULED, "table": "client_quota"}
    assert "client_quota" in str(said) and "DUMMY_col" in str(said)
    assert "client_quota" not in move.return_failed("Beta", reason)


def test_the_return_failure_escapes_the_words():
    text = move.return_failed("Beta", EVIL)
    assert "<b>Бета</b>" not in text and "&lt;b&gt;" in text, text
    text = move.return_failed("Beta", {"why": UNRULED, "table": EVIL})
    assert "Бета" not in text and "&lt;" not in text, text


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
