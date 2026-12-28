"""Ресурсы хоста на шлюзе: своего такта у `health` нет — такт монитора шлюза берёт чтение (`taken`) и пишет его
(`observed`); серии и тревоги те же, что у такта сервера.

Цена ошибки: свой такт рядом с тактом монитора — одно железо мерят дважды, серия идёт вдвое быстрее; чтение, которое
само пишет или двигает серии, — вторая запись на карту памяти; свежесть по чужому периоду — исправный замер назван
устаревшим.
"""
from __future__ import annotations

import pytest

from awgbot.agent.health import build as health_build
from awgbot.agent.health._host import core as health_host
from awgbot.agent.health.model import FRESH_TICKS
from awgbot.agent.kernel.host import HostRefused
from tests5.kit import FakeHost

from . import _make

GW_HIGH = "evt_health_gateway_load_high"


def _stand(tmp_path, readings, **settings):
    host = FakeHost()
    for m in readings:
        host.answer("host.metrics", m)
    return _make.health_stand(tmp_path, host=host, role="gateway",
                              settings={"app.monitoring.alert_streak": 2, **settings})


@pytest.mark.parametrize("role, ticks", [("server", {"health.measure"}), ("gateway", set())])
def test_only_the_server_has_its_own_measuring_tick(tmp_path, role, ticks):
    st = _make.health_stand(tmp_path, role=role)
    assert {j.name for j in st.built.jobs if not j.roles or role in j.roles} == ticks


def test_a_reading_writes_nothing_until_it_is_recorded(tmp_path):
    st = _stand(tmp_path, _make.loads(10, 40))
    before = st.kernel.commits
    got = st.api.taken()
    assert st.kernel.commits == before and st.api.resources() is None, "чтение записало замер"
    st.api.observed(got)
    assert st.kernel.commits - before == 1, "замер, серии и события — не одна запись"
    assert st.api.resources() == got.resources


def test_the_streaks_go_one_step_a_reading_and_the_first_one_is_a_warmup(tmp_path):
    st = _stand(tmp_path, _make.loads(*[95] * 5))
    _make.gateway_beat(st)                       # прогрев: два чтения с окном
    _make.gateway_beat(st)
    assert st.events.kinds() == [], "тревога раньше длины серии"
    _make.gateway_beat(st)
    assert sorted(st.events.kinds()) == [(GW_HIGH, "cpu"), (GW_HIGH, "disk"), (GW_HIGH, "ram")]


def test_a_refused_reading_keeps_the_base_and_the_last_measure(tmp_path):
    st = _stand(tmp_path, _make.loads(10, 10))
    _make.gateway_beat(st)
    kept = st.api.resources()
    st.fakehost.reset("host.metrics").refuse("host.metrics", "failed", why="exit", detail="DUMMY")
    with pytest.raises(HostRefused):
        st.api.taken()
    assert st.api.resources() == kept
    st.fakehost.reset("host.metrics").answer("host.metrics", _make.loads(10, 10, 60)[-1])
    assert st.api.taken().resources.cpu.shown == 60, "отказ потерял базу загрузки процессора"


def test_the_hardware_of_a_reading_asks_the_host_for_the_power_word_only(tmp_path):
    st = _stand(tmp_path, [_make.metrics(board=True, temp_mc=51_000)] * 2)
    st.fakehost.answer("host.throttled", 5)
    got = st.api.taken()
    before = len(st.fakehost.ops())
    hw = st.api.hardware(static=False, taken=got)
    assert (hw.temp_mc, hw.throttled) == (51_000, 5)
    assert st.fakehost.ops()[before:] == ["host.throttled"], "железо такта прочитано вторым чтением"


def test_the_smart_of_a_reading_is_asked_of_its_root_device(tmp_path):
    st = _stand(tmp_path, [_make.metrics(root_dev="/dev/sda")] * 2)
    st.fakehost.answer("host.smart", "OK").answer("host.kernels", _make.kernels(1, ()))
    got = st.api.taken()
    assert st.api.hardware(taken=got).smart == "ok"
    assert st.fakehost.ops().count("host.metrics") == 2, "первое чтение процесса — два с окном, третьего нет"


def test_the_freshness_follows_the_period_given_by_the_role(tmp_path):
    st = _stand(tmp_path, _make.loads(10, 10))
    own = health_build.build(st.base, host=health_host.Core(st.fakehost), sleep=lambda s: None,
                             hostname=lambda: _make.HOSTNAME, period=lambda: 600)
    own.api.observed(own.api.taken())
    st.clock.shift(seconds=FRESH_TICKS * 600)
    assert own.api.resources().fresh is True, "свежесть замера — по чужому периоду"
    st.clock.shift(seconds=1)
    assert own.api.resources().fresh is False
