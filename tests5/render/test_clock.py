"""Часы показа `render.clock.Clock`: правила показа от переданных пояса и «сейчас», ввод даты по кругу (вводимая часть —
без метки пояса, секунды — только ненулевые), конец срока без метки (`end_bare`), тихие часы, и те же строки, что писали
прежние форматтеры (образцы записаны с них в поясе с летним временем)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from awgbot.proto.types import Moment
from awgbot.render import moment as _m
from awgbot.render.clock import INFINITY, YEARS, Clock

PLUS5 = timezone(timedelta(hours=5))
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=PLUS5)


def at(dt: datetime) -> Moment:
    return Moment(dt.astimezone(_m.STORE_TZ).isoformat(timespec="seconds"))


def copied(shown: str) -> str:
    """Что человек получает, скопировав строку сообщения: разметки нет."""
    return re.sub(r"<[^>]+>", "", shown)


C = Clock(PLUS5, NOW)


def test_the_year_is_shown_only_when_it_is_not_the_current_one():
    this_year = at(datetime(2026, 10, 12, 18, 0, tzinfo=PLUS5))
    last_year = at(datetime(2025, 10, 12, 18, 0, tzinfo=PLUS5))
    assert C.date(this_year).count(".") == 1 and C.date(last_year).endswith(".25")
    assert C.dt(this_year).startswith(C.date(this_year) + " ") and C.dt(last_year).startswith(C.date(last_year) + " ")


def test_no_seconds_on_the_screen_and_in_the_input_only_when_not_zero():
    even = at(datetime(2026, 10, 12, 18, 0, tzinfo=PLUS5))
    odd = at(datetime(2026, 10, 12, 18, 0, 37, tzinfo=PLUS5))
    assert C.dt(even) == C.dt(odd) and C.clock(even) == C.clock(odd)
    assert copied(C.fmt_input(even)).count(":") == 1
    assert copied(C.fmt_input(odd)).count(":") == 2


@pytest.mark.parametrize("tz, label", [(PLUS5, "UTC+5"), (timezone(timedelta(hours=-3, minutes=-30)), "UTC-3:30"),
                                       (timezone.utc, "UTC"), (timezone(timedelta(hours=5, minutes=30)), "UTC+5:30")])
def test_the_label_is_the_offset_of_the_zone_of_the_display(tz, label):
    clock = Clock(tz, NOW)
    assert clock.label() == label
    assert clock.dt(at(NOW)).endswith(f"({label})"), "на экране момент — с меткой пояса показа"
    assert "(" not in copied(clock.fmt_input(at(NOW))), "вводимая часть — только то, что принимает ввод, без метки"


def test_the_label_follows_summer_time_of_the_moment():
    berlin = ZoneInfo("Europe/Berlin")
    assert Clock(berlin, datetime(2026, 7, 1, 12, tzinfo=berlin)).label() == "UTC+2"
    assert Clock(berlin, datetime(2026, 1, 1, 12, tzinfo=berlin)).label() == "UTC+1"


CIRCLE = [datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc) + timedelta(hours=37 * i, seconds=(0 if i % 3 else 41))
          for i in range(240)]


@pytest.mark.parametrize("tz", [PLUS5, timezone.utc, timezone(timedelta(hours=-9, minutes=-30)),
                                ZoneInfo("Europe/Berlin"), ZoneInfo("America/New_York")])
def test_the_input_part_read_back_is_the_same_moment(tz):
    clock = Clock(tz, NOW)
    for dt in CIRCLE:
        if dt.astimezone(tz).fold or (dt.astimezone(tz) + timedelta(hours=1)).fold:
            continue                                     # повторный час осени — первое из двух, отдельно ниже
        m = at(dt)
        shown = copied(clock.fmt_input(m))
        assert clock.parse_input(shown) == m, shown


def test_the_repeated_autumn_hour_is_read_as_the_first_of_two():
    ny = ZoneInfo("America/New_York")
    clock = Clock(ny, NOW)
    first = datetime(2026, 11, 1, 1, 30, tzinfo=ny)                     # 01:30 бывает дважды
    assert clock.parse_input("01.11.2026 01:30") == at(first)


@pytest.mark.parametrize("text", ["", "15.09.26 12:00", "15.09.26", "32.09.2026 12:00", "32.09.2026", "15.13.2026",
                                  "15.09.2026 24:00", "15.09.2026 12:60", "15.09.2026 12:00 (UTC+3)",
                                  "15.09.2026 (UTC+5)", "15.09.2026 12", "15.09.2026 12:00 UTC+5", "завтра",
                                  "15/09/2026 12:00", "<code>15.09.2026 12:00</code>", "<code>15.09.2026</code>"])
def test_input_not_by_the_form_is_none(text):
    assert C.parse_input(text) is None


def test_a_date_without_time_is_midnight_of_the_zone_of_the_display():
    assert C.parse_input("15.09.2026") == at(datetime(2026, 9, 15, 0, 0, tzinfo=PLUS5))
    assert C.parse_input(" 15.09.2026 ") == C.parse_input("15.09.2026 00:00") == C.parse_input("15.09.2026 00:00:00")


def test_midnight_of_the_spring_day_is_shifted_forward_only_where_the_change_is_at_midnight():
    beirut = ZoneInfo("Asia/Beirut")                     # 29.03.2026 часы идут с 00:00 сразу на 01:00
    assert Clock(beirut, NOW).parse_input("29.03.2026") == at(datetime(2026, 3, 29, 1, 0, tzinfo=beirut))
    berlin = ZoneInfo("Europe/Berlin")                   # тот же день, переход в 02:00 — полночь обычная
    assert Clock(berlin, NOW).parse_input("29.03.2026") == at(datetime(2026, 3, 29, 0, 0, tzinfo=berlin))


def parse_dt_sec(s: str, tz) -> datetime:
    """Прежний разбор ввода срока, один в один, с поясом показа аргументом вместо модульного."""
    raw = " ".join(s.split())
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            wall = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return wall.replace(tzinfo=tz).astimezone(timezone.utc).astimezone(tz)
    raise ValueError(f"не дата: {s!r}")


THREE_FORMS = [form for dt in CIRCLE for form in (dt.strftime("%d.%m.%Y %H:%M:%S"), dt.strftime("%d.%m.%Y %H:%M"),
                                                  dt.strftime("%d.%m.%Y"))]


@pytest.mark.parametrize("tz", [PLUS5, timezone.utc, ZoneInfo("Europe/Berlin"), ZoneInfo("America/New_York"),
                                ZoneInfo("Asia/Beirut"), ZoneInfo("America/Santiago")])
def test_the_same_moment_as_the_old_input_on_all_three_forms(tz):
    clock = Clock(tz, NOW)
    edges = ["29.03.2026", "29.03.2026 00:30", "06.09.2026", "08.03.2026 02:30", "01.11.2026 01:30:15",
             "1.9.2026", "1.9.2026 7:05", "01.9.2026 7:5:3", "5.11.2026 1:30", "9.3.2026 0:0"]
    for text in THREE_FORMS + edges:
        assert clock.parse_input(text) == at(parse_dt_sec(text, tz)), text


def test_spaces_around_the_input_do_not_matter():
    assert C.parse_input("  15.09.2026   12:00 ") == C.parse_input("15.09.2026 12:00") is not None


def test_no_current_value_gives_an_empty_input_part():
    assert C.fmt_input(None) == ""


@pytest.mark.parametrize("start, end, hour, quiet", [
    (20, 7, 21, True), (20, 7, 3, True), (20, 7, 7, False), (20, 7, 12, False), (20, 7, 20, True),
    (1, 5, 1, True), (1, 5, 4, True), (1, 5, 5, False), (1, 5, 0, False), (8, 8, 8, False)])
def test_quiet_hours_with_and_without_midnight(start, end, hour, quiet):
    assert Clock(PLUS5, NOW.replace(hour=hour)).quiet(start, end) is quiet


def test_quiet_hours_are_by_the_zone_of_the_display_not_by_the_offset_of_now():
    now = datetime(2026, 11, 29, 21, 0, tzinfo=timezone.utc)                # 02:00 следующего дня в UTC+5
    assert Clock(PLUS5, now).quiet(1, 5) and not Clock(timezone.utc, now).quiet(1, 5)


@pytest.mark.parametrize("tz", [PLUS5, ZoneInfo("Europe/Berlin")])
def test_the_bare_end_is_the_end_without_its_label_and_nothing_else(tz):
    """Конец срока без метки пояса — в строке «Период» карточки и во всплывашках итога: срок в последний месяц
    обязан нести время отключения, как и `end`, без метки — потеряли бы час отключения на стыке месяцев."""
    clock = Clock(tz, NOW)
    for dt in CIRCLE:
        m = at(dt)
        full, bare = clock.end(m), clock.end_bare(m)
        assert "(" not in bare, bare
        assert full in (bare, f"{bare} ({_m.tz_label(dt, tz)})"), (full, bare)


def test_an_endless_period_ends_with_infinity():
    assert C.end(None) == INFINITY


def test_ago_and_remaining_are_counted_from_now_of_the_clock():
    assert C.ago(at(NOW - timedelta(minutes=5))) == "5 мин назад"
    assert C.ago(at(NOW)) == "только что"
    assert C.remaining(3 * 86400 + 7200) == "3 дня 2 часа"


HOST_REF = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
BERLIN = ZoneInfo("Europe/Berlin")
# момент; на экране, дата, время, конец срока, часть ввода (как скопирует человек), «назад» — строки прежних
# форматтеров для пояса BERLIN и «сейчас» HOST_REF: прошлый год, зима и лето, завтра, этот и следующий месяц
SAMPLES = [
    ("2025-05-12T09:00:00+00:00", "12.05.25 11:00 (UTC+2)", "12.05.25", "11:00 (UTC+2)", "12.05.25 11:00 (UTC+2)",
     "12.05.2025 11:00", "399 дн 1 ч назад"),
    ("2026-05-06T15:00:41+00:00", "06.05 17:00 (UTC+2)", "06.05", "17:00 (UTC+2)", "06.05 17:00 (UTC+2)",
     "06.05.2026 17:00:41", "39 дн 18 ч назад"),
    ("2026-06-14T10:00:00+00:00", "14.06 12:00 (UTC+2)", "14.06", "12:00 (UTC+2)", "14.06 12:00 (UTC+2)",
     "14.06.2026 12:00", "24 ч назад"),
    ("2026-06-15T15:00:41+00:00", "15.06 17:00 (UTC+2)", "15.06", "17:00 (UTC+2)", "15.06 17:00 (UTC+2)",
     "15.06.2026 17:00:41", None),
    ("2026-06-16T10:00:00+00:00", "16.06 12:00 (UTC+2)", "16.06", "12:00 (UTC+2)", "16.06 12:00 (UTC+2)",
     "16.06.2026 12:00", None),
    ("2026-06-17T15:00:41+00:00", "17.06 17:00 (UTC+2)", "17.06", "17:00 (UTC+2)", "17.06 17:00 (UTC+2)",
     "17.06.2026 17:00:41", None),
    ("2026-07-03T09:00:00+00:00", "03.07 11:00 (UTC+2)", "03.07", "11:00 (UTC+2)", "03.07", "03.07.2026 11:00",
     None),
    ("2026-07-30T15:00:41+00:00", "30.07 17:00 (UTC+2)", "30.07", "17:00 (UTC+2)", "30.07",
     "30.07.2026 17:00:41", None),
    ("2027-01-01T10:00:00+00:00", "01.01.27 11:00 (UTC+1)", "01.01.27", "11:00 (UTC+1)", "01.01.27",
     "01.01.2027 11:00", None),
]


@pytest.mark.parametrize("iso, shown, date, clock_, end, typed, ago", SAMPLES)
def test_the_same_strings_as_the_old_formatters(iso, shown, date, clock_, end, typed, ago):
    clock = Clock(BERLIN, HOST_REF.astimezone(BERLIN))
    m = at(datetime.fromisoformat(iso))
    assert (clock.dt(m), clock.date(m), clock.clock(m), clock.end(m)) == (shown, date, clock_, end)
    assert copied(clock.fmt_input(m)) == typed
    assert clock.parse_input(typed) == m
    assert clock.end_bare(m) == end.split(" (")[0], "конец без метки — тот же конец, только без неё"
    assert (clock.ago(m) if ago is not None else None) == ago


def test_the_label_and_the_quiet_hours_as_the_old_formatters():
    clock = Clock(BERLIN, HOST_REF.astimezone(BERLIN))
    assert clock.label() == "UTC+2"
    assert [clock.quiet(start, end) for start, end in ((20, 7), (1, 5), (9, 18), (6, 6))] == [False, False, True, False]


@pytest.mark.parametrize("tz", [PLUS5, timezone(timedelta(hours=-8))], ids=["east", "west"])
def test_a_year_out_of_the_calendar_of_people_is_a_typo_and_not_a_date(tz):
    """У краёв календаря к дате не прибавить и дня: продление такого профиля падало бы внутренней ошибкой."""
    clock = Clock(tz, NOW)
    first, last = YEARS
    for text in ("01.01.0001", "31.12.9999 23:59", f"31.12.{first - 1} 23:59", f"01.01.{last + 1}"):
        assert clock.parse_input(text) is None, text
    for text in (f"01.01.{first}", f"31.12.{last} 23:59"):
        assert clock.parse_input(text) is not None, text
