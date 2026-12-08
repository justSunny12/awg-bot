"""Слово, которое перестало быть правдой: ждущая тревога при вернувшейся норме и ждущий отбой при вернувшейся беде
снимаются с нити ресурса на краю серии; взведение по доставке не трогается.

Цена ошибки: тревога, не дошедшая, пока беда шла, приходит, когда беды уже нет, а следом — «восстановлено»;
ждущее «восстановлено» приходит посреди вернувшейся беды; в покое каждый такт пишет в базу снятие пустой нити.
"""
from __future__ import annotations

import pytest

from awgbot.agent.health.model import Streak
from awgbot.proto import events_load
from tests5.kit import FakeHost

from . import _make

TICK = "health.measure"
HIGH, OK = "evt_health_resource_high", "evt_health_resource_recovered"
ONLY_RAM = {"resource_alerts.thresholds_percent.cpu": 100, "resource_alerts.thresholds_percent.disk": 100}


@pytest.mark.parametrize("need", [1, 2, 3])
@pytest.mark.parametrize("armed,bad", [(True, True), (False, False)])
def test_stale_comes_once_on_the_edge_of_the_series(need, armed, bad):
    s = Streak()
    words = []
    for _ in range(need + 4):
        s, w = s.step(bad, armed=armed, need=need)
        words.append(w)
    assert words == [None] * (need - 1) + ["stale"] + [None] * 4, "слово «устарело» не ровно один раз на краю"


@pytest.mark.parametrize("need", [1, 3])
def test_the_words_for_people_are_not_replaced_by_stale(need):
    assert Streak(hi=need - 1).step(True, armed=False, need=need)[1] == "high"
    assert Streak(lo=need - 1).step(False, armed=True, need=need)[1] == "recovered"


def _thread() -> str:
    return events_load.thread_key(HIGH, "ram")


def _ram(st) -> list[str]:
    return [t for t, _ in st.events.withdrawn if t == _thread()]


def _stand(tmp_path, *pcts):
    fh = FakeHost()
    for m in _make.loads(*pcts):
        fh.answer("host.metrics", m)
    return _make.health_stand(tmp_path, host=fh, settings={"app.monitoring.alert_streak": 2, **ONLY_RAM})


def _ticks(st, n):
    for _ in range(n):
        st.tick(TICK)


def test_an_undelivered_alarm_is_taken_off_when_the_norm_comes_and_no_recovery_follows(tmp_path):
    st = _stand(tmp_path, *[95] * 4, *[10] * 12)
    _ticks(st, 3)                                    # прогрев, затем две высоких — тревога
    assert st.events.kinds() == [(HIGH, "ram")]
    st.events.clear()
    _ticks(st, 2)
    assert _ram(st) == [_thread()], "ждущая тревога не снята на краю нормы"
    assert st.events.kinds() == [], "отбой тревоги, которая не дошла"
    st.events.clear()
    _ticks(st, 6)
    assert st.events.kinds() == [] and _ram(st) == [], "после снятия — отбой или новое снятие"


def test_a_waiting_recovery_is_taken_off_when_the_trouble_comes_back(tmp_path):
    st = _stand(tmp_path, *[95] * 4, 10, 10, 95, 95, 95, 10, 10, 10)
    _ticks(st, 3)
    _make.ack(st, "health.resource_armed", HIGH, "ram", {"value": 95, "threshold": 80})
    st.events.clear()
    _ticks(st, 2)
    assert st.events.kinds() == [(OK, "ram")]
    st.events.clear()
    _ticks(st, 3)
    assert _ram(st) == [_thread()], "ждущий отбой не снят при вернувшейся беде"
    assert st.events.kinds() == [], "взведённая тревога сказана снова"
    st.events.clear()
    _ticks(st, 2)
    assert st.events.kinds() == [(OK, "ram")], "после нормы нет отбоя: взведение потеряно"


def test_at_rest_nothing_is_taken_off(tmp_path):
    st = _stand(tmp_path, *[10] * 16)
    _ticks(st, 3)                                    # серии нормы дошли до потолка
    st.events.clear()
    _ticks(st, 10)
    assert st.events.withdrawn == [] and st.events.kinds() == [], "в покое владелец снимает нити"
