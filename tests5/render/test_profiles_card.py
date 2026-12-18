"""Строки карточки профиля от простых значений: подписка на каждом варианте, счёт приостановки против потолка,
строка состояния доступа по причинам, места и доступ через шлюзы, трафик; приостановка на время блокировки не
повторяется третьей строкой.

Цена ошибки: истёкшая подписка показана живой, приостановленная — истекающей, счёт приостановки — без потолка
или с чужим потолком, ручная блокировка с приостановкой говорит об одном факте дважды.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import get_args

from awgbot.agent.blocks.model import ManualProfile

from awgbot.render.clock import Clock
from awgbot.render.profiles import card as words
from awgbot.render.profiles import terms

MANUAL = get_args(ManualProfile)
TZ = timezone(timedelta(hours=5))
CLOCK = Clock(TZ, datetime(2026, 9, 15, 12, 0, tzinfo=TZ))
NEAR = "2026-09-17T12:00:00+05:00"


def _sub(**over) -> words.SubFacts:
    base = dict(kind="month", start="2026-08-18T12:00:00+05:00", end=NEAR, end_shown=NEAR, expired=False,
                left_s=2 * 86400, warned=False, pause_mode=None, pause_until=None)
    return words.SubFacts(**{**base, **over})


def test_every_variant_of_the_subscription_line_differs():
    variants = [_sub(), _sub(warned=True), _sub(expired=True), _sub(end=None, end_shown=None),
                _sub(pause_mode="user", pause_until="2026-09-22T12:00:00+05:00"), _sub(pause_mode="admin_fixed")]
    lines = [words.sub_text(CLOCK, v) for v in variants]
    assert len(set(lines)) == len(lines)
    assert all(line.startswith("💳 ") for line in lines)
    assert words.sub_text(CLOCK, _sub(kind=None)) != words.sub_text(CLOCK, _sub())


def test_the_time_left_is_brief_and_counts_days_up():
    assert terms.left_brief(86400 + 1) == terms.left_brief(2 * 86400)
    assert len({terms.left_brief(s) for s in (2 * 86400, 5 * 3600, 40 * 60, 10)}) == 4
    assert terms.left_brief(10) == terms.left_brief(60)


def test_an_expired_subscription_does_not_count_the_time_left():
    assert words.sub_text(CLOCK, _sub(expired=True, left_s=0)) != words.sub_text(CLOCK, _sub(left_s=0))


def test_the_pause_count_is_against_the_cap_of_the_answer_and_absent_without_one():
    assert words.pause_line(4, 24, "month") != words.pause_line(30, 24, "month")
    assert words.pause_line(30, 24, "month") != words.pause_line(30, 24, "year")
    assert words.pause_line(4, 0, "week") == ""


def test_the_access_line_names_one_cause_by_priority():
    lines = {words.access_line(frozenset(r)) for r in ({"traffic_profile", "paused", "expiry"}, {"paused", "expiry"},
                                                         {"expiry"})}
    assert len(lines) == 3 and "" not in lines
    assert words.access_line(frozenset({"admin_silent"})) == ""


def _card(reasons: set[str], admin_pause: bool) -> list[str]:
    return words.card(head="h", reasons=frozenset(reasons), admin_pause=admin_pause, sub="s", pause="", seats="d",
                      traffic="t", rf="", migration="", manual=MANUAL).split("\n")


def test_a_pause_under_a_manual_block_is_said_once():
    assert words.access_line(frozenset({"paused"})) not in _card({"admin_notified", "paused"}, admin_pause=True)
    assert words.access_line(frozenset({"paused"})) in _card({"paused"}, admin_pause=False)
    assert words.access_line(frozenset({"traffic_profile"})) in _card({"admin_notified", "paused", "traffic_profile"},
                                                                      admin_pause=True)


def test_seats_and_the_access_through_gateways():
    assert words.seats_line(2, 3, None) != words.seats_line(2, 0, None)
    shown = {words.seats_line(2, 3, rf) for rf in ((2, 2), (1, 2), (0, 2), (0, 0))}
    assert len(shown) == 3                            # «выкл» — и без устройств, и без включённых


def test_the_migration_is_a_paragraph_of_its_own_at_the_end():
    lines = words.card(head="h", reasons=frozenset(), admin_pause=False, sub="s", pause="", seats="d", traffic="t",
                       rf="r", migration="m", manual=MANUAL).split("\n")
    assert lines[-2:] == ["", "m"]


def test_traffic_without_a_limit_and_without_traffic_is_said_in_words():
    assert words.traffic_line(0, 0, 0, 0) != words.traffic_line(0, 0, 100, 0)
    assert words.traffic_line(1, 1, 100, 0) != words.traffic_line(1, 1, 100, 5)


def test_why_there_is_no_access_has_one_source_with_the_main_of_the_user():
    from awgbot.render.panel import client
    assert [words.access_line({r}) for r in ("traffic_profile", "paused", "expiry")] == [
        client.TRAFFIC_EXHAUSTED, client.PAUSED, client.EXPIRED]


def test_the_pause_count_is_of_a_year_or_a_month_only_and_without_a_cap_it_is_the_bare_count():
    assert [words.pause_line(3, 5, k) for k in ("day", "week", None)] == ["", "", ""]
    assert words.pause_line(0, 0, "month") == "" and words.pause_line(0, 0, "year") == ""
    left = words.pause_line(2, 0, "month")           # потолок выключен настройкой, счёт остался — одно число
    capped = words.pause_line(2, 24, "month")
    assert left and capped.startswith(left + " ") and capped.endswith(" 24")
    assert len(capped.split()) == len(left.split()) + 2, "между счётом и потолком не одно слово"
    assert words.pause_line(30, 0, "month") == words.pause_line(2, 0, "month").replace("2", "30")
    assert words.pause_line(0, 24, "month") != ""    # потолок есть — пустой счёт виден
