"""Слова экрана «💳 Подписка» пользователя (`render/subscriptions/card.py`): статус — от самого сильного (пауза сильнее
истёкшей, истёкшая — «истекает» и блокировки, «истекает» — блокировки); бессрочная и истёкшая — без строки периода; период без
начала — только конец; остаток — только у активной; склонение числа устройств; пауза без срока — без «до»;
неизвестный вид периода — без слова вида; счёт дней и правила — только у активной и истекающей.

Цена ошибки: на паузе экран говорит «истекла» и человек идёт продлевать; приостановленный администратором видит
«активна»; бессрочная показывает «до None»; «до 1 устройств» и «до 21 устройств».
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.panel.client import SUBSCRIPTION
from awgbot.render.panel.holder import ADMIN_PAUSE_STATUS
from awgbot.render.screen import head
from awgbot.render.subscriptions import card as words
from awgbot.render.timeutil import left_brief

TZ = timezone(timedelta(hours=5))
CLOCK = Clock(TZ, datetime(2026, 11, 10, 12, 0, tzinfo=TZ))
START = Moment("2026-10-15T12:00:00+05:00")
END = Moment("2026-12-15T12:00:00+05:00")
UNTIL = Moment("2026-11-17T12:00:00+05:00")
ACTIVE = words.Facts(kind="month", start=START, end=END, expired=False, left_s=86400 * 35, warned=False, pausing=None,
                     balance=12, blocked=False)
OWN = words.Pausing(own=True, since=Moment("2026-11-08T12:00:00+05:00"), until=UNTIL, used=2, reserved=7)
ADMIN = replace(OWN, own=False)
TERMS = "terms"


def _card(f: words.Facts) -> list[str]:
    return words.card(CLOCK, f, month_days=3, year_days=30, terms=TERMS).split("\n")


def _head(f: words.Facts) -> str:
    return _card(f)[0]


@pytest.mark.parametrize("facts, want", [
    (replace(ACTIVE, pausing=OWN, expired=True, warned=True, blocked=True), "pause_user"),
    (replace(ACTIVE, pausing=ADMIN, expired=True), "pause_admin"),
    (replace(ACTIVE, expired=True, warned=True, blocked=True), "expired"),
    (replace(ACTIVE, end=None, warned=True), "forever"),
    (replace(ACTIVE, warned=True, blocked=True), "expiring"),
    (replace(ACTIVE, blocked=True), "active"),
], ids=["pause_over_expired", "admin_pause_over_expired", "expired_over_expiring_and_block", "forever",
        "expiring_over_block", "active"])
def test_the_strongest_state_is_the_one(facts, want):
    assert words.state(facts) == want


def test_a_pause_is_said_over_the_expired_status():
    """Срок на паузе заморожен: «истекла» на паузе была бы неправдой."""
    paused = _card(replace(ACTIVE, pausing=OWN, expired=True))
    assert paused[0] == _head(replace(ACTIVE, pausing=OWN)), "статус паузы, а не истёкшей"
    assert words.EXPIRED_HINT not in paused
    assert ADMIN_PAUSE_STATUS in _head(replace(ACTIVE, pausing=ADMIN, expired=True))


def test_the_expired_status_hides_the_expiring_and_the_block_and_names_the_way_out():
    gone = replace(ACTIVE, expired=True, left_s=0)
    assert _head(replace(gone, warned=True, blocked=True)) == _head(gone), "истёкшая сильнее «истекает» и блокировки"
    assert words.EXPIRED_HINT in _card(gone)
    assert CLOCK.dt_bare(END) in _head(gone), "истекла — когда"
    assert not any(x.startswith("📅") for x in _card(gone)), "конец назван в статусе — строки периода нет"


def test_the_expiring_status_hides_the_block_and_says_how_soon():
    soon = replace(ACTIVE, warned=True, left_s=3 * 86400)
    assert _head(replace(soon, blocked=True)) == _head(soon)
    assert left_brief(soon.left_s) in _head(soon)


def test_a_block_changes_only_the_active_status():
    assert _head(replace(ACTIVE, blocked=True)) != _head(ACTIVE), "закрытый администратором доступ — не «активна»"
    assert _card(replace(ACTIVE, blocked=True))[1:] == _card(ACTIVE)[1:]


def test_a_forever_subscription_has_no_period_line_and_no_pause_lines():
    lines = _card(replace(ACTIVE, kind=None, start=None, end=None, left_s=0))
    assert not any(x.startswith("📅") for x in lines) and "None" not in "\n".join(lines)
    assert lines == [lines[0], "", TERMS], "бессрочной — только шапка и условия"
    assert _head(replace(ACTIVE, kind="month", end=None)) == lines[0], "вид периода у бессрочной не назван"


def test_the_period_has_the_start_when_it_is_known_and_the_end_alone_otherwise():
    full, bare = _card(ACTIVE)[1], _card(replace(ACTIVE, start=None))[1]
    assert full.startswith("📅") and CLOCK.period(START, END) in full
    assert bare.startswith("📅") and CLOCK.dt(END) in bare and CLOCK.period(START, END) not in bare
    assert CLOCK.date(START) not in bare and "→" not in bare, "без начала — только конец, не «конец → конец»"


def test_the_left_time_is_said_only_on_the_active_period():
    left = left_brief(ACTIVE.left_s)
    assert left in _card(ACTIVE)[1]
    assert left not in _card(replace(ACTIVE, warned=True))[1], "у «истекает» остаток уже в статусе"


def test_a_pause_without_a_term_has_no_until():
    """Открытая пауза: статус и строка паузы без конца — короче, чем со сроком, и без «None»."""
    open_ = replace(ACTIVE, pausing=replace(OWN, until=None))
    timed = replace(ACTIVE, pausing=OWN)
    assert _head(timed).startswith(_head(open_)) and _head(timed) != _head(open_)
    assert CLOCK.dt_bare(UNTIL) in _head(timed)
    assert "None" not in "\n".join(_card(open_))
    pause_open = [x for x in _card(open_) if CLOCK.date(OWN.since) in x]
    pause_timed = [x for x in _card(timed) if CLOCK.date(OWN.since) in x]
    assert len(pause_open) == len(pause_timed) == 1 and CLOCK.dt_bare(UNTIL) in pause_timed[0]
    assert CLOCK.dt_bare(UNTIL) not in pause_open[0]
    assert f"{OWN.used}/{OWN.reserved}" in pause_open[0], "счёт дней идущей паузы"


def test_the_balance_and_the_rules_are_only_on_the_active_and_expiring():
    """Счёт и правила начислений — где паузу можно поставить; у истёкшей и на паузе администратора — нет."""
    rules = words.card(CLOCK, ACTIVE, month_days=4, year_days=33, terms=TERMS)
    assert all(x in rules for x in ("+4 ", "+33 ", str(12 * 4), str(2 * 33))), "начисления и потолки — из правил"
    for f in (replace(ACTIVE, expired=True), replace(ACTIVE, pausing=ADMIN)):
        assert "+33 " not in words.card(CLOCK, f, month_days=4, year_days=33, terms=TERMS)
    assert "+33 " in words.card(CLOCK, replace(ACTIVE, warned=True), month_days=4, year_days=33, terms=TERMS)


def test_an_unknown_kind_names_no_kind():
    odd = _head(replace(ACTIVE, kind="decade"))
    assert odd == _head(replace(ACTIVE, kind=None)) != _head(ACTIVE)
    assert "decade" not in odd
    assert odd == head(SUBSCRIPTION, value=words._status(CLOCK, ACTIVE, "active")), "без пустого слова через « · »"


def _seats(n: int) -> str:
    """Слово при числе устройств в строке условий."""
    part = words.terms_line(0, n, False).split(" · ")[1]
    return part.rsplit(" ", 1)[1]


def test_the_devices_are_declined_by_the_number():
    unlimited = words.terms_line(0, 0, False).split(" · ")[1]
    many = unlimited.rsplit(" ", 1)[1]
    assert unlimited.startswith("∞"), "без предела — «∞»"
    assert _seats(1) == _seats(21) == _seats(101) != many, "«до 1 устройства», «до 21 устройства»"
    assert _seats(5) == _seats(2) == _seats(11) == _seats(12) == _seats(111) == many, \
        "«до 5 устройств», «до 11 устройств»"
    assert words.terms_line(0, 21, False).split(" · ")[1].split(" ")[1] == "21"


def test_the_terms_name_the_rf_access_only_when_given():
    assert len(words.terms_line(0, 3, True).split(" · ")) == 3
    assert len(words.terms_line(0, 3, False).split(" · ")) == 2
