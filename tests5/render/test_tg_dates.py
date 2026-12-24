"""Даты богатых экранов: `Clock.tg_dt`, `tg_d`, `tg_r` и атом `rich.when`.

Цена ошибки: администратор видит даты не в поясе сервера, в котором вводит и планирует; пользователь — в чужом
поясе; живое время только что обновлённого экрана мелькает секундами (а править сообщение по таймеру нельзя);
момент дальше предела Telegram или негодный тег — и Telegram отвергает всё сообщение; прежние методы, которыми
живут всплывашки и кнопки, меняют вид.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.proto.types import Moment
from awgbot.render import moment as _m
from awgbot.render.clock import FRESH_S, TG_AHEAD_S, Clock
from awgbot.render.textfmt import rich

PLUS5 = timezone(timedelta(hours=5))
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=PLUS5)
TAG = re.compile(r'<tg-time unix="(\d+)" format="(\w+)">([^<]*)</tg-time>')

SERVER = Clock(PLUS5, NOW)
VIEWER = Clock(PLUS5, NOW, viewer=True)


def at(when: datetime) -> Moment:
    return Moment(when.astimezone(_m.STORE_TZ).isoformat(timespec="seconds"))


def tag(html: str) -> tuple[int, str, str]:
    found = TAG.fullmatch(html)
    assert found is not None, html
    return int(found[1]), found[2], found[3]


SOON = NOW + timedelta(days=3, hours=6)


def test_the_viewer_gets_the_date_drawn_by_telegram_with_the_server_text_inside():
    assert tag(VIEWER.tg_dt(at(SOON))) == (int(SOON.timestamp()), "dt", SERVER.dt_bare(at(SOON)))
    assert tag(VIEWER.tg_d(at(SOON))) == (int(SOON.timestamp()), "d", SERVER.date(at(SOON)))


def test_the_admin_gets_the_old_text_in_the_server_zone_without_a_zone_label():
    assert SERVER.tg_dt(at(SOON)) == SERVER.dt_bare(at(SOON)) and "<" not in SERVER.tg_dt(at(SOON))
    assert SERVER.tg_d(at(SOON)) == SERVER.date(at(SOON))


@pytest.mark.parametrize("clock", [SERVER, VIEWER], ids=["admin", "viewer"])
def test_live_time_is_drawn_by_telegram_for_every_role(clock):
    past = NOW - timedelta(hours=2)
    assert tag(clock.tg_r(at(past)))[:2] == (int(past.timestamp()), "r")
    assert tag(clock.tg_r(at(SOON)))[:2] == (int(SOON.timestamp()), "r")


@pytest.mark.parametrize("ago_s, shift", [(0, FRESH_S), (1, FRESH_S), (FRESH_S - 1, FRESH_S), (FRESH_S, 0),
                                          (FRESH_S + 1, 0), (-1, 0), (-30, 0)])
def test_live_time_younger_than_a_minute_in_the_past_moves_a_minute_back(ago_s, shift):
    when = NOW - timedelta(seconds=ago_s)
    assert tag(VIEWER.tg_r(at(when)))[0] == int(when.timestamp()) - shift
    assert FRESH_S == 60


@pytest.mark.parametrize("clock", [SERVER, VIEWER], ids=["admin", "viewer"])
def test_beyond_the_telegram_limit_ahead_is_text(clock):
    edge = NOW + timedelta(seconds=TG_AHEAD_S)
    beyond = edge + timedelta(minutes=1)
    assert TG_AHEAD_S == 1098 * 86400
    assert tag(clock.tg_r(at(edge)))[0] == int(edge.timestamp())
    assert clock.tg_r(at(beyond)) == clock.dt_bare(at(beyond))
    assert VIEWER.tg_dt(at(beyond)) == SERVER.dt_bare(at(beyond))
    assert VIEWER.tg_d(at(beyond)) == SERVER.date(at(beyond))
    assert tag(VIEWER.tg_d(at(edge)))[0] == int(edge.timestamp())


def test_the_old_methods_do_not_depend_on_who_looks():
    for name in ("dt", "date", "clock", "dt_bare", "clock_bare", "ago"):
        assert getattr(VIEWER, name)(at(SOON)) == getattr(SERVER, name)(at(SOON)), name
    assert VIEWER.end(at(SOON)) == SERVER.end(at(SOON)) and VIEWER.period(at(NOW), at(SOON)) == SERVER.period(at(NOW), at(SOON))
    assert Clock(PLUS5, NOW).viewer is False, "часы без слова о смотрящем — прежние, в поясе показа"


def test_the_atom_writes_the_tag_and_escapes_the_text():
    assert rich.when(1_700_000_000, "dt", "a<b & c") == \
        '<tg-time unix="1700000000" format="dt">a&lt;b &amp; c</tg-time>'
    assert rich.TIME_FORMATS == {"dt", "d", "r"}


@pytest.mark.parametrize("unix, fmt, text", [
    (0, "dt", "x"), (-5, "dt", "x"), (True, "dt", "x"), (1.5, "dt", "x"), ("1700000000", "dt", "x"),
    (1_700_000_000, "t", "x"), (1_700_000_000, "", "x"), (1_700_000_000, 'dt" onclick="', "x"),
    (1_700_000_000, "dt", ""), (1_700_000_000, "dt", "a\nb"),
])
def test_the_atom_refuses_what_telegram_would_refuse(unix, fmt, text):
    with pytest.raises(ValueError):
        rich.when(unix, fmt, text)
