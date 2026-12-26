"""Слова экрана «💳 Подписка» пользователя (`render/subscriptions/card.py`): состояние — от самого сильного (пауза сильнее
истёкшей, истёкшая — «истекает» и блокировки, «истекает» — блокировки); бессрочная — без периода; период без начала —
только конец, на паузе — без конца: он ещё сдвинется; склонение числа устройств; пауза без срока — без «до»; неизвестный
вид периода — без строки вида; счёт дней и правила — только у активной и истекающей; слово-кнопка — только у строки
приостановки.

Цена ошибки: на паузе экран говорит «истекла» и человек идёт продлевать; приостановленный администратором видит
«активна»; бессрочная показывает «до None»; «до 1 устройств» и «до 21 устройств».
"""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.panel.client import RENEW
from awgbot.render.panel.holder import ADMIN_PAUSE_STATUS
from awgbot.render.subscriptions import card as words
from awgbot.render.subscriptions.terms import STATE
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

TZ = timezone(timedelta(hours=5))
CLOCK = Clock(TZ, datetime(2026, 11, 10, 12, 0, tzinfo=TZ), viewer=True)
START = Moment("2026-10-15T12:00:00+05:00")
END = Moment("2026-12-15T12:00:00+05:00")
UNTIL = Moment("2026-11-17T12:00:00+05:00")
ACTIVE = words.Facts(kind="month", start=START, end=END, expired=False, warned=False, pausing=None, balance=12, blocked=False)
OWN = words.Pausing(own=True, since=Moment("2026-11-08T12:00:00+05:00"), until=UNTIL, used=2, reserved=7)
ADMIN = replace(OWN, own=False)
STEPS = (Step("main", "m:main"), Step("here"))
TERMS, ACT = "terms", "act"
_ROW = re.compile(r'<tr><td>(.*?)</td><td align="right">(.*?)</td></tr>')


def _card(f: words.Facts, month: int = 3, year: int = 30, act: str = ACT) -> str:
    return words.card(STEPS, CLOCK, f, month=(month, 12), year=(year, 2), terms=TERMS, act=act)


def _rows(f: words.Facts, act: str = ACT) -> dict[str, str]:
    return dict(_ROW.findall(_card(f, act=act)))


def _state(f: words.Facts) -> str:
    return _rows(f)[STATE]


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


def test_a_pause_is_said_over_the_expired_state():
    """Срок на паузе заморожен: «истекла» на паузе была бы неправдой."""
    paused = replace(ACTIVE, pausing=OWN)
    assert _card(replace(paused, expired=True)) == _card(paused) and RENEW not in _card(paused)
    assert _state(replace(ACTIVE, pausing=ADMIN, expired=True)) == ADMIN_PAUSE_STATUS


def test_the_expired_state_hides_the_expiring_and_the_block_and_names_the_way_out():
    gone = replace(ACTIVE, expired=True)
    assert _state(replace(gone, warned=True, blocked=True)) == _state(gone), "истёкшая сильнее «истекает» и блокировки"
    assert _card(gone).endswith(rich.para(RENEW)), "где продлить; правил начисления нет"
    assert CLOCK.tg_dt(END) in _state(gone) and words.PAUSE not in _rows(gone)


def test_the_expiring_state_hides_the_block_and_says_how_soon():
    soon = replace(ACTIVE, warned=True)
    assert _state(replace(soon, blocked=True)) == _state(soon) != _state(ACTIVE)
    assert CLOCK.tg_r(END) in _state(soon)


def test_a_block_changes_only_the_active_state():
    blocked = replace(ACTIVE, blocked=True)
    assert _state(blocked) != _state(ACTIVE), "закрытый администратором доступ — не «активна»"
    assert {**_rows(blocked), STATE: ""} == {**_rows(ACTIVE), STATE: ""}


def test_a_forever_subscription_has_no_period_and_no_pause():
    forever = replace(ACTIVE, kind=None, start=None, end=None)
    assert list(_rows(forever)) == [words.KIND, STATE, words.TERMS], "бессрочной — вид, состояние и условия"
    assert "None" not in _card(forever) and "<blockquote" not in _card(forever)
    assert _state(forever) in _state(ACTIVE) and _state(forever) != _state(ACTIVE), "активна, но без конца"
    assert _rows(replace(ACTIVE, kind="month", end=None))[words.KIND] == _rows(forever)[words.KIND], "вид периода не назван"


def test_the_period_has_the_start_when_it_is_known_and_the_end_alone_otherwise():
    full, bare = _rows(ACTIVE)[words.PERIOD], _rows(replace(ACTIVE, start=None))[words.PERIOD]
    assert full.startswith(CLOCK.tg_d(START)) and full.endswith(CLOCK.tg_dt(END))
    assert bare.endswith(CLOCK.tg_dt(END)) and "→" not in bare, "без начала — только конец, не «конец → конец»"


@pytest.mark.parametrize("pausing", [OWN, ADMIN], ids=["own", "admin"])
def test_the_period_of_a_pause_names_no_end(pausing):
    """Конец сдвинется на дни паузы, а сколько их выйдет, ещё неизвестно."""
    paused = replace(ACTIVE, pausing=pausing)
    assert CLOCK.tg_d(START) in _rows(paused)[words.PERIOD] and CLOCK.tg_dt(END) not in _card(paused)
    assert "None" not in _card(replace(paused, start=None)) and words.PERIOD in _rows(replace(paused, start=None))
    assert words.PERIOD not in _rows(replace(paused, end=None)), "у бессрочной сдвигать нечего"


def test_a_pause_without_a_term_has_no_until():
    open_, timed = replace(ACTIVE, pausing=replace(OWN, until=None)), replace(ACTIVE, pausing=OWN)
    assert _state(timed).startswith(_state(open_)) and _state(timed).endswith(CLOCK.tg_dt(UNTIL))
    assert "None" not in _card(open_)
    said = _rows(timed)[words.PAUSE]
    assert said == _rows(open_)[words.PAUSE] and CLOCK.tg_d(OWN.since) in said
    assert re.findall(r"\d+", said.rsplit(" · ", 2)[1]) == [str(OWN.used), str(OWN.reserved)], "счёт дней идущей паузы"


def test_the_balance_and_the_rules_are_only_on_the_active_and_expiring():
    """Счёт и правила начислений — где паузу можно поставить; у истёкшей и на паузе — нет."""
    for f in (ACTIVE, replace(ACTIVE, warned=True)):
        rules = _card(f, 4, 33).partition("<blockquote expandable>")[2]
        assert all(x in rules for x in ("+4 ", "+33 ", str(12 * 4), str(2 * 33))), "начисления и потолки — из правил"
        assert _rows(f)[words.PAUSE].startswith(str(ACTIVE.balance))
    for f in (replace(ACTIVE, expired=True), replace(ACTIVE, pausing=ADMIN), replace(ACTIVE, pausing=OWN)):
        assert "+33 " not in _card(f, 4, 33)
    assert words.RETURNS in _card(replace(ACTIVE, pausing=OWN)) and words.RETURNS not in _card(replace(ACTIVE, pausing=ADMIN))


def test_the_word_button_stands_only_at_the_pause():
    for f in (ACTIVE, replace(ACTIVE, pausing=OWN)):
        assert [k for k, v in _rows(f).items() if v.endswith(f" · {ACT}")] == [words.PAUSE]
        assert _rows(f, "")[words.PAUSE] == _rows(f)[words.PAUSE].removesuffix(f" · {ACT}"), "нечего — без хвоста"
    for f in (replace(ACTIVE, expired=True), replace(ACTIVE, pausing=ADMIN), replace(ACTIVE, end=None)):
        assert words.PAUSE not in _rows(f)


def test_an_unknown_kind_has_no_kind_row():
    odd = replace(ACTIVE, kind="decade")
    assert _card(odd) == _card(replace(ACTIVE, kind=None)) and words.KIND in _rows(ACTIVE)
    assert words.KIND not in _rows(odd) and "decade" not in _card(odd)


def _seats(n: int) -> str:
    """Слово при числе устройств в строке условий."""
    return words.terms(0, n, False).split(" · ")[1].rsplit(" ", 1)[1]


def test_the_devices_are_declined_by_the_number():
    unlimited = words.terms(0, 0, False).split(" · ")[1]
    many = unlimited.rsplit(" ", 1)[1]
    assert unlimited.startswith("∞"), "без предела — «∞»"
    assert _seats(1) == _seats(21) == _seats(101) != many, "«до 1 устройства», «до 21 устройства»"
    assert _seats(5) == _seats(2) == _seats(11) == _seats(12) == _seats(111) == many, \
        "«до 5 устройств», «до 11 устройств»"
    assert words.terms(0, 21, False).split(" · ")[1].split(" ")[1] == "21"


def test_the_terms_name_the_rf_access_only_when_given():
    assert len(words.terms(0, 3, True).split(" · ")) == 3
    assert len(words.terms(0, 3, False).split(" · ")) == 2
