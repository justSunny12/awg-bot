"""Модуль канала Telegram: чей канал — по ответу Telegram и по запомненному слову опроса;
пороги «бот на второй стороне отвечает» и «не принимает сообщения».

Цена ошибки: «Telegram не ответил», ставшее «получателя нет», — срыв переезда или рычаг
мимо живого бота на резерве; своя отметка о передаче, принятая за слово Telegram, — away
без факта; порог, разный у рычага и пульта, — один и тот же ответ Telegram ведёт в две
стороны.
"""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram import right
from awgbot.agent.channels.telegram.model import HookInfo, Verdict

pytestmark = pytest.mark.unit

R = "2026-03-01T10:00:00+03:00"
BEFORE, AFTER = "2026-03-01T09:59:00+03:00", "2026-03-01T10:00:30+03:00"
HOOK = "https://203.0.113.9:8443/DUMMY"

WORDS = {
    "none": {},
    "mine": {"state": "mine", "why": ""},
    "webhook": {"state": "away", "why": "webhook"},
    "webhook_info": {"state": "away", "why": "webhook_info"},
    "released": {"state": "away", "why": "released"},
    "bare": {"state": "away", "why": ""},
    "junk": {"state": "other"},
}


@pytest.mark.parametrize("word, held, told", [
    ("none", "mine", "unknown"),
    ("mine", "mine", "mine"),
    ("webhook", "peer", "peer"),
    ("webhook_info", "peer", "peer"),
    ("released", "peer", "unknown"),
    ("bare", "peer", "unknown"),
    ("junk", "mine", "unknown"),
])
def test_the_remembered_word_without_a_moment(word, held, told):
    w = {**WORDS[word], "since": AFTER} if WORDS[word] else {}
    assert right.held(w).owner == held
    assert right.told(w).owner == told


@pytest.mark.parametrize("when, fresh_strict, fresh_inclusive", [
    (BEFORE, False, False), (R, False, True), (AFTER, True, True),
])
@pytest.mark.parametrize("word", ["webhook", "mine", "released"])
def test_a_word_said_before_the_moment_is_not_known_rather_than_negative(word, when, fresh_strict, fresh_inclusive):
    w = {**WORDS[word], "since": when}
    strict, inclusive = right.After(since=R), right.After(since=R, inclusive=True)
    told = right.told(w, inclusive).owner
    assert told == ({"webhook": "peer", "mine": "mine", "released": "unknown"}[word] if fresh_inclusive else "unknown")
    held = right.held(w, strict).owner
    if word == "mine":
        assert held == "mine", "своё право от момента не зависит"
    else:
        assert held == ("peer" if fresh_strict else "unknown")
    assert "none" not in (told, held), "не узнать — не «получателя нет»"


def test_fractions_of_a_second_decide_when_both_sides_have_them():
    w = {"state": "away", "why": "webhook", "since": BEFORE, "at_ts": 10.5}
    assert right.held(w, right.After(since=R, at_ts=10.0)).owner == "peer"
    assert right.held(w, right.After(since=R)).owner == "unknown", "без долей у момента — по строке"
    assert right.held({**w, "at_ts": 10.0}, right.After(since=R, at_ts=10.0)).owner == "unknown"


@pytest.mark.parametrize("info, owner", [
    (None, "unknown"),
    (HookInfo(url="", pending=0), "mine"),
    (HookInfo(url=HOOK, pending=3, error="DUMMY", error_at="2026-03-01T10:00:00+03:00"), "peer"),
])
def test_what_telegram_answers_is_the_verdict_of_check(info, owner):
    v = right.owner_of(info)
    assert v.owner == owner
    if info is not None:
        assert (v.pending, v.error, v.error_at) == (info.pending, info.error, info.error_at)
    else:
        assert v == Verdict(owner="unknown")


NOW = 1_000_000.0


def _moment(ts: float) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


@pytest.mark.parametrize("url, pending, err_ago, answers, failing", [
    (HOOK, 0, None, True, False),
    (HOOK, right.HOOK_PENDING_MAX, None, True, False),
    (HOOK, right.HOOK_PENDING_MAX + 1, None, False, False),
    (HOOK, 1, 60, False, True),
    (HOOK, 0, 60, False, False),
    (HOOK, 1, right.HOOK_ERR_S, True, False),
    (HOOK, 1, right.HOOK_ERR_S + 1, True, False),
    ("", 9, 60, False, False),
])
def test_one_threshold_for_the_lever_and_the_pult_by_verdict_and_by_the_old_answer(url, pending, err_ago,
                                                                                    answers, failing):
    err = 0 if err_ago is None else NOW - err_ago
    old = {"url": url, "pending_update_count": pending, "last_error_date": err}
    new = Verdict(owner="peer" if url else "mine", pending=pending, error_at=_moment(err) if err else None)
    assert right.answers(old, NOW) is answers and right.answers(new, NOW) is answers
    assert right.failing(old, NOW) is failing and right.failing(new, NOW) is failing
    assert right.queue(old) == right.queue(new) == pending


@pytest.mark.parametrize("info", [
    None, Verdict(owner="unknown"),
    {"url": HOOK, "pending_update_count": "много", "last_error_date": NOW - 60},
    {"url": HOOK, "pending_update_count": 1, "last_error_date": "вчера"},
])
def test_no_answer_and_an_unreadable_answer_satisfy_no_threshold(info):
    assert right.answers(info, NOW) is False and right.failing(info, NOW) is False and right.queue(info) == 0
