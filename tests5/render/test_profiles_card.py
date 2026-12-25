"""Строки карточки профиля администратора от простых значений: подписка и период на каждом варианте, одна строка «почему
закрыт» (ручная блокировка — прежде прочих, обе ручные — своими словами), счёт паузы против потолка, места, трафик с
добавкой месяца, доступ через шлюзы, таблица условий без пустых строк, шапка.

Цена ошибки: истёкшая подписка показана живой, приостановленная — истекающей; закрытый блокировкой профиль назван
закрытым трафиком, а исчерпанный трафик под блокировкой не виден вовсе; счёт паузы — без потолка, с чужим потолком
или «из 0»; снять паузу нечем — строки с кнопкой нет; переполненные места выглядят как обычные; пустая строка таблицы
висит без значения; карточка с двумя причинами выше карточки с одной.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import get_args

import pytest

from awgbot.agent.blocks.model import ManualProfile
from awgbot.proto.types import Moment
from awgbot.render.blocks import NOTIFIED, SILENT
from awgbot.render.clock import INFINITY, Clock
from awgbot.render.profiles import card as words
from awgbot.render.profiles import kinds, terms
from awgbot.render.profiles.roster import spent
from awgbot.render.textfmt.fit import Step
from awgbot.render.timeutil import left_brief
from awgbot.render.units import volume

MANUAL = get_args(ManualProfile)
TZ = timezone(timedelta(hours=5))
CLOCK = Clock(TZ, datetime(2026, 9, 15, 12, 0, tzinfo=TZ))
START = Moment("2026-08-18T12:00:00+05:00")
NEAR = Moment("2026-09-17T12:00:00+05:00")          # конец в месяце «сейчас»: со временем
NO_VERBS = words.Verbs(extend="", period="", lift="", seats="", traffic="", rf="")
GB = 1024 ** 3


def _sub(**over) -> words.SubFacts:
    base = dict(kind="month", start=START, end=NEAR, expired=False, left_s=2 * 86400, warned=False, pause_mode=None,
                pause_until=None)
    return words.SubFacts(**{**base, **over})


def _rows(table: str) -> list[str]:
    return re.findall(r"<tr>.*?</tr>", table)


# подписка и период

def test_every_variant_of_the_subscription_value_differs():
    variants = [_sub(), _sub(warned=True), _sub(expired=True), _sub(end=None),
                _sub(pause_mode="user", pause_until=Moment("2026-09-22T12:00:00+05:00")), _sub(pause_mode="admin_fixed")]
    said = [words.sub_value(CLOCK, v) for v in variants]
    assert len(set(said)) == len(said), said
    assert "" not in said


def test_the_live_subscription_says_the_time_left_and_the_expired_does_not():
    assert left_brief(2 * 86400) in words.sub_value(CLOCK, _sub())
    assert left_brief(2 * 86400) in words.sub_value(CLOCK, _sub(warned=True))
    assert words.sub_value(CLOCK, _sub(expired=True, left_s=0)) != words.sub_value(CLOCK, _sub(left_s=0))
    assert words.sub_value(CLOCK, _sub(expired=True, left_s=0)) == words.sub_value(CLOCK, _sub(expired=True, left_s=99))


def test_the_pause_of_the_owner_says_until_when_and_a_pause_wins_over_expiry():
    until = Moment("2026-09-22T12:00:00+05:00")
    assert CLOCK.date(until) in words.sub_value(CLOCK, _sub(pause_mode="user", pause_until=until))
    assert words.sub_value(CLOCK, _sub(pause_mode="admin_fixed", expired=True)) == \
        words.sub_value(CLOCK, _sub(pause_mode="admin_fixed")), "на паузе подписка не «истекла»: срок стоит"


def test_every_variant_of_the_period_value_differs():
    variants = [_sub(), _sub(expired=True), _sub(start=None), _sub(kind=None), _sub(end=None)]
    said = [words.period_value(CLOCK, v) for v in variants]
    assert len(set(said)) == len(said), said
    assert words.period_value(CLOCK, _sub(end=None)) == words.period_value(CLOCK, _sub(end=None, start=None, kind=None))


def test_the_period_ends_with_the_time_without_the_zone_label_and_the_expired_with_the_date():
    """Время конца в последний месяц — час отключения; метки пояса в строке нет: её говорит экран ввода."""
    live, gone = words.period_value(CLOCK, _sub()), words.period_value(CLOCK, _sub(expired=True))
    assert CLOCK.end_bare(NEAR) in live and CLOCK.label() not in live
    assert CLOCK.date(NEAR) in gone and CLOCK.end_bare(NEAR) not in gone
    assert CLOCK.date(START) in live and kinds.nominative("month") in live


def test_the_period_without_a_kind_has_no_trailing_separator():
    bare, kinded = words.period_value(CLOCK, _sub(kind=None)), words.period_value(CLOCK, _sub())
    assert kinded.startswith(bare) and len(kinded) > len(bare) and not bare.rstrip().endswith("·")


# почему доступа нет

@pytest.mark.parametrize("reason, line", [("traffic_profile", words.TRAFFIC_EXHAUSTED), ("paused", words.PAUSED),
                                          ("expiry", words.EXPIRED)])
def test_every_reason_of_a_closed_access_has_its_own_bold_line(reason, line):
    assert words.closed_line(frozenset({reason})) == f"<b>{line}</b>"


def test_an_open_access_has_no_line():
    assert words.closed_line(frozenset()) == ""


def test_the_closed_line_names_one_cause_by_priority():
    assert words.closed_line(frozenset({"traffic_profile", "paused", "expiry"})) == f"<b>{words.TRAFFIC_EXHAUSTED}</b>"
    assert words.closed_line(frozenset({"paused", "expiry"})) == f"<b>{words.PAUSED}</b>"


@pytest.mark.parametrize("other", [set(), {"traffic_profile"}, {"paused", "expiry"}, {"traffic_profile", "paused"}])
@pytest.mark.parametrize("manual", [{SILENT}, {NOTIFIED}, {SILENT, NOTIFIED}])
def test_a_manual_block_comes_before_every_other_cause(manual, other):
    said = words.closed_line(frozenset(manual | other))
    assert words.BLOCKED in said, said
    assert not any(line in said for line in (words.TRAFFIC_EXHAUSTED, words.PAUSED, words.EXPIRED)), said
    assert said == words.closed_line(frozenset(manual)), "прочие причины не меняют строку ручной блокировки"


def test_each_manual_block_and_both_have_their_own_words():
    said = [words.closed_line(frozenset(r)) for r in ({SILENT}, {NOTIFIED}, {SILENT, NOTIFIED})]
    assert len(set(said)) == 3, said


@pytest.mark.parametrize("reasons", [{SILENT, NOTIFIED, "traffic_profile", "paused", "expiry"}, {"expiry"}, {SILENT}])
def test_the_closed_line_is_a_single_line(reasons):
    said = words.closed_line(frozenset(reasons))
    assert "\n" not in said and "<br>" not in said


@pytest.mark.parametrize("reason", MANUAL)
def test_every_manual_reason_of_the_contract_is_a_block(reason):
    assert words.BLOCKED in words.closed_line(frozenset({reason}))


def test_traffic_exhausted_under_a_manual_block_is_seen_in_the_traffic_row():
    """Строка «почему закрыт» говорит о блокировке; что и трафик кончился — видно у трафика."""
    over, fine = words.traffic_value(60 * GB, 50 * GB, 0, over=True), words.traffic_value(60 * GB, 50 * GB, 0, over=False)
    assert over != fine and over.endswith(fine) and fine == spent(60 * GB, 50 * GB)


# счёт паузы

@pytest.mark.parametrize("kind", ["day", "week", None])
def test_the_pause_count_is_of_a_year_or_a_month_only(kind):
    assert words.pause_value(3, 5, kind, lifting=False) == ""
    assert words.pause_value(3, 0, kind, lifting=False) == ""


@pytest.mark.parametrize("kind", ["month", "year"])
def test_the_pause_count_against_the_cap(kind):
    capped = words.pause_value(2, 24, kind, lifting=False)
    assert capped.startswith("2 ") and capped.endswith(" 24") and len(capped.split()) == 3, capped
    assert words.pause_value(0, 24, kind, lifting=False) != "", "потолок есть — пустой счёт виден"


@pytest.mark.parametrize("kind", ["month", "year"])
def test_a_zero_cap_gives_the_bare_count_or_no_line(kind):
    """Потолок выключен настройкой: «из 0» читалось бы как ошибка."""
    assert words.pause_value(0, 0, kind, lifting=False) == ""
    assert words.pause_value(2, 0, kind, lifting=False) == "2"
    assert words.pause_value(30, 0, kind, lifting=False) == "30"


def test_a_count_above_the_cap_names_the_cap_of_its_kind():
    month, year = words.pause_value(30, 24, "month", lifting=False), words.pause_value(30, 24, "year", lifting=False)
    assert month != year
    for said in (month, year):
        assert said.startswith("30") and "24" in said and said != words.pause_value(4, 24, "month", lifting=False)
    assert words.pause_value(24, 24, "month", lifting=False) == words.pause_value(2, 24, "month", lifting=False).replace(
        "2 ", "24 ", 1), "ровно потолок — обычный счёт"


@pytest.mark.parametrize("kind, cap", [("day", 5), ("week", 0), (None, 0), ("month", 0), ("year", 0)])
def test_a_pause_that_can_be_lifted_always_has_its_row(kind, cap):
    """Кнопка снятия — в строке счёта: без строки паузу не снять."""
    assert words.pause_value(0, cap, kind, lifting=True) == "0"
    assert words.pause_value(3, cap, kind, lifting=True) == "3"


def test_a_lifted_pause_with_a_cap_is_the_count_against_it():
    assert words.pause_value(2, 24, "month", lifting=True) == words.pause_value(2, 24, "month", lifting=False)


# места, трафик, шлюзы

def test_the_seats_with_a_limit_without_one_and_over_it():
    with_limit, unlimited = words.seats_value(2, 3), words.seats_value(2, 0)
    assert with_limit != unlimited and INFINITY in unlimited and INFINITY not in with_limit
    assert words.seats_value(3, 3) == with_limit.replace("2", "3", 1), "ровно предел — не переполнение"
    over = words.seats_value(4, 3)
    assert over != with_limit.replace("2", "4", 1) and "4" in over and "3" in over, over
    assert words.seats_value(9, 0) == unlimited.replace("2", "9", 1), "без предела переполнения нет"


def test_the_traffic_bonus_of_the_month_is_shown_next_to_the_limit():
    plain, bonus = words.traffic_value(8 * GB, 50 * GB, 0, over=False), words.traffic_value(8 * GB, 50 * GB, 5 * GB,
                                                                                            over=False)
    assert bonus != plain and "5" in bonus
    assert re.sub(r"\(\+[^)]*\)", "", bonus) == plain, "добавка — только вставкой у предела, единица одна"
    assert bonus.split()[-1] == plain.split()[-1]


def test_the_traffic_without_a_limit_ignores_the_bonus():
    assert words.traffic_value(GB, 0, 5 * GB, over=False) == words.traffic_value(GB, 0, 0, over=False)
    assert INFINITY in words.traffic_value(GB, 0, 0, over=False)


def test_the_access_through_gateways_off_on_all_and_on_some():
    used = 3 * GB
    said = {"off": words.rf_value(0, 3, used), "all": words.rf_value(3, 3, used), "some": words.rf_value(2, 3, used),
            "denied": words.rf_past(used, allowed=False), "switched off": words.rf_past(used, allowed=True)}
    assert len({said["off"], said["all"], said["some"], said["denied"]}) == 4, said
    assert said["denied"] != said["switched off"]
    assert all(s.endswith(volume(used)) for s in said.values()), said
    assert "2" in said["some"] and "3" in said["some"]
    assert words.rf_value(4, 3, used) == said["all"], "включено больше, чем устройств, — всё равно «на всех»"


def test_the_access_through_gateways_shows_a_zero_traffic_too():
    assert words.rf_value(2, 3, 0).endswith(volume(0))


# таблица и карточка

def test_empty_values_give_no_rows_and_their_verbs_go_with_them():
    verbs = words.Verbs(extend="E1", period="P1", lift="L1", seats="S1", traffic="T1", rf="R1")
    table = words.terms(verbs, sub="s", period="", pause="", seats="d", traffic="", rf="", migration="")
    assert len(_rows(table)) == 2, table
    assert "E1" in table and "S1" in table
    assert not any(v in table for v in ("P1", "L1", "T1", "R1")), table
    assert words.terms(NO_VERBS, sub="", period="", pause="", seats="", traffic="", rf="", migration="") == ""


def test_the_rows_go_in_their_order_and_a_verb_follows_its_value():
    table = words.terms(words.Verbs(extend="E1", period="", lift="", seats="", traffic="", rf=""), sub="s1",
                        period="p1", pause="z1", seats="d1", traffic="t1", rf="r1", migration="m1")
    rows = _rows(table)
    labels = [terms.SUB, terms.PERIOD, words.PAUSE, terms.SEATS, terms.TRAFFIC, words.RF, words.MIGRATION]
    assert len(rows) == len(labels)
    assert all(label in row for label, row in zip(labels, rows)), rows
    assert "s1 · E1" in rows[0] and "m1" in rows[-1]


def test_the_head_says_pending_online_and_offline_apart_and_keeps_the_name_as_given():
    said = [words.head_line("<a>N</a>", pending=p, online=o) for p, o in ((True, False), (False, True), (False, False))]
    assert len(set(said)) == 3 and all("<a>N</a>" in s for s in said)
    assert words.head_line("<a>N</a>", pending=True, online=True) == said[0], "не входил — «ждёт», а не «онлайн»"


def _card(closed: str) -> str:
    return words.card([Step("root", "x"), Step("N")], words.head_line("N", pending=False, online=False), closed,
                      words.terms(NO_VERBS, sub="s", period="", pause="", seats="d", traffic="", rf="", migration=""),
                      [("dev", "on")], "")


def test_the_card_has_no_empty_closed_line_and_is_not_taller_with_two_reasons():
    open_ = _card(words.closed_line(frozenset()))
    one = _card(words.closed_line(frozenset({"expiry"})))
    many = _card(words.closed_line(frozenset({SILENT, NOTIFIED, "traffic_profile", "paused", "expiry"})))
    head = words.head_line("N", pending=False, online=False)
    assert f"<p>{head}</p>" in open_, "доступ есть — шапка без пустой строки под ней"
    assert one.count("<br>") == many.count("<br>") == open_.count("<br>") + 1
