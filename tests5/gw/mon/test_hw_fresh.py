"""Свежесть железа шлюза (`Hardware.fresh`) — то же правило, что у проверок (`Health.fresh`).

Цена ошибки: карточка показывает температуру и SMART, снятые до того, как монитор встал, как текущие; пустое
железо до первого замера выглядит свежим «всё в порядке»; железо и проверки расходятся в том, что устарело.
"""
from __future__ import annotations

from awgbot.agent.health.model import FRESH_TICKS

from ._make import PERIOD_MIN, mon_stand, tick


def test_no_measure_yet_is_unknown_fields_and_not_fresh(tmp_path):
    st, _ = mon_stand(tmp_path)
    hw = st.api.hardware()
    assert hw.fresh is False, "железо до первого замера названо свежим"
    assert (hw.temp_mc, hw.power, hw.smart, hw.kernels_total) == (None, None, None, None), \
        "«замера нет» подменено значениями"


def test_a_tick_measures_fresh_hardware(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.temp_mc = 52_000
    tick(st, scene)
    hw = st.api.hardware()
    assert (hw.fresh, hw.temp_mc) == (True, 52_000)


def test_hardware_goes_stale_with_the_checks_after_two_ticks(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.temp_mc = 52_000
    tick(st, scene)
    scene.clock.shift(minutes=FRESH_TICKS * PERIOD_MIN)                 # от замера такта — ровно два периода
    hw = st.api.hardware()
    assert hw.fresh is True, "железо ровно двух тактов уже названо устаревшим"
    assert st.api.state().fresh is True
    scene.clock.shift(seconds=1)
    hw = st.api.hardware()
    assert hw.fresh is False, "железо старше двух тактов названо свежим"
    assert hw.temp_mc == 52_000, "устаревшее железо потеряло значения"


def test_the_monitor_period_setting_moves_the_threshold(tmp_path):
    st, scene = mon_stand(tmp_path, settings={"app.gateway.monitor_minutes": 10})
    tick(st, scene, minutes=10)
    scene.clock.shift(minutes=FRESH_TICKS * 10)
    assert st.api.hardware().fresh is True, "порог свежести железа не по периоду монитора"
    scene.clock.shift(minutes=1)
    assert st.api.hardware().fresh is False


def test_a_measure_later_than_the_clock_is_stale_and_the_state_is_measured_live(tmp_path):
    """Часы шагнули назад: момент замера позже часов — возраст не узнать, замер несвежий; `state()` мерит живьём, а
    не отдаёт сохранённое."""
    st, scene = mon_stand(tmp_path)
    scene.temp_mc = 52_000
    tick(st, scene)
    kept = st.api.state().at
    scene.clock.step_back(seconds=5)
    assert st.api.hardware().fresh is False, "железо с моментом позже часов названо свежим"
    assert st.api.state().at != kept, "замер с моментом позже часов отдан как свежий, без живого замера"
