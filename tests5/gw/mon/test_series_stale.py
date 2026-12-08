"""Серии монитора: слово, которое перестало быть правдой, снимается с нити серии на краю — ждущая тревога при
вернувшейся норме, ждущий отбой при вернувшейся беде.

Цена ошибки: тревога о лежащем линке, не дошедшая, пока линк лежал, приходит, когда он уже поднялся, а следом —
«поднялся»; ждущее «поднялся» приходит посреди вернувшейся аварии.
"""
from __future__ import annotations

import pytest

from awgbot.proto import events_load

from ._make import ARMED, PERIOD_MIN, ack, mon_stand, tick, warm
from .test_series import EVERY, SERIES, SET, _kinds


def _gone(st, clear: str) -> int:
    thread = events_load.thread_key(clear)
    return sum(1 for t, _ in st.events.withdrawn if t == thread)


@pytest.mark.parametrize("series", list(SERIES))
def test_an_undelivered_alarm_is_taken_off_on_the_norm_edge(tmp_path, series):
    bad, good, alarm, variant, clear = SERIES[series]
    m = EVERY.get(series, PERIOD_MIN)
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    bad(scene)
    tick(st, scene, m)
    tick(st, scene, m)
    assert _kinds(st, series) == [(alarm, variant)]
    st.events.clear()
    good(scene)
    for _ in range(4):
        tick(st, scene, m)
    assert _gone(st, clear) == 1, f"{series}: ждущая тревога не снята один раз на краю нормы"
    assert _kinds(st, series) == [], f"{series}: отбой тревоги, которая не дошла"


@pytest.mark.parametrize("series", list(SERIES))
def test_a_waiting_recovery_is_taken_off_when_the_trouble_comes_back(tmp_path, series):
    bad, good, alarm, variant, clear = SERIES[series]
    m = EVERY.get(series, PERIOD_MIN)
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    bad(scene)
    tick(st, scene, m)
    tick(st, scene, m)
    ack(st, ARMED, alarm, variant, dict(st.events.of(alarm)[-1].fields))
    good(scene)
    tick(st, scene, m)
    tick(st, scene, m)
    assert [k for k, _ in _kinds(st, series)][-1] == clear
    st.events.clear()
    bad(scene)
    for _ in range(4):
        tick(st, scene, m)
    assert _gone(st, clear) == 1, f"{series}: ждущий отбой не снят при вернувшейся беде"
    assert _kinds(st, series) == [], f"{series}: взведённая тревога сказана снова"
    good(scene)
    tick(st, scene, m)
    tick(st, scene, m)
    assert [k for k, _ in _kinds(st, series)] == [clear], f"{series}: после нормы нет отбоя"


def test_every_series_has_its_thread():
    """Серия без нити дала бы отказ такта ровно на краю «устарело»."""
    from typing import get_args

    from awgbot.agent.gw.mon.model import Series
    from awgbot.agent.gw.mon.series import _THREAD_OF
    assert set(_THREAD_OF) == set(get_args(Series)), "нить названа не у каждой серии"
    for kind in _THREAD_OF.values():
        assert events_load.thread_key(kind), kind
