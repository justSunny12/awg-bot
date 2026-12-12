"""Такт `health.measure`: серии и тревоги загрузки процессора, памяти и диска; их отбой; действия после доставки.

Цена ошибки: тревога «сервер перегружен» приходит каждый такт, а у шлюза с неработающим ботом — письмом каждые пять минут
(действие после выпуска не взвело её); приходит с первого замера процесса, когда процессор ещё не с чем
сравнить; не приходит при 79,6 % «как 80 %» — или приходит, хотя порог не пройден; отбой без тревоги.
"""
from __future__ import annotations

import pytest

from tests5.kit import FakeHost

from . import _make

TICK = "health.measure"
HIGH, OK = "evt_health_resource_high", "evt_health_resource_recovered"
GW_HIGH, GW_OK = "evt_health_gateway_load_high", "evt_health_gateway_load_recovered"


def _host(*readings):
    host = FakeHost()
    for m in readings:
        host.answer("host.metrics", m)
    return host


def _ticks(st, n):
    for _ in range(n):
        st.tick(TICK)


def _stand(tmp_path, readings, *, streak=1, role="server", **settings):
    conf = {"app.monitoring.alert_streak": streak, **settings}
    return _make.health_stand(tmp_path, host=_host(*readings), role=role, settings=conf)


def test_the_first_reading_of_the_process_is_a_warmup_and_moves_no_series(tmp_path):
    """Первый замер процесса серий не двигает: загрузку процессора не с чем сравнить (первый такт — два чтения
    с окном)."""
    st = _stand(tmp_path, _make.loads(95, 95))
    st.tick(TICK)
    assert st.events.kinds() == [], "тревога с первого замера процесса"


def test_without_processor_ticks_the_first_tick_is_no_warmup(tmp_path):
    """Прогрев — такт, давший загрузку процессора: без тиков процессора серии памяти и диска идут с первого такта,
    иначе на хосте без тиков они не пошли бы никогда."""
    st = _stand(tmp_path, [_make.metrics(cpu=None, ram=(10_000, 500), data=(1000, 10))])
    st.tick(TICK)
    assert st.events.kinds() == [(HIGH, "ram")], "без процессора первый такт посчитан прогревом"


def test_a_streak_of_high_readings_raises_one_alarm_per_resource(tmp_path):
    st = _stand(tmp_path, _make.loads(*[95] * 4), streak=2)           # первый такт — два чтения
    _ticks(st, 2)
    assert st.events.kinds() == [], "тревога раньше длины серии"
    st.tick(TICK)
    assert sorted(st.events.kinds()) == [(HIGH, "cpu"), (HIGH, "disk"), (HIGH, "ram")], \
        "тревога не по каждому ресурсу или лишняя"


def test_the_alarm_names_the_shown_value_and_the_threshold(tmp_path):
    st = _stand(tmp_path, _make.loads(*[90] * 2),
                **{"resource_alerts.thresholds_percent.ram": 70})
    _ticks(st, 2)
    ram = [e for e in st.events.of(HIGH) if e.variant == "ram"]
    assert len(ram) == 1
    assert (ram[0].fields["value"], ram[0].fields["threshold"]) == (90, 70), "тревога назвала не тот замер или порог"


def test_just_under_the_threshold_is_the_norm_though_it_shows_as_the_threshold(tmp_path):
    """79,6 % при пороге 80: человеку показывается «80», а с порогом сравниваются сотые — это норма."""
    st = _stand(tmp_path, _make.loads(*[79.6] * 3))
    _ticks(st, 3)
    assert st.events.kinds() == [], "79,6 % при пороге 80 принято за превышение"
    got = st.api.resources()
    assert got is not None and got.ram is not None
    assert (got.ram.shown, got.ram.centi) == (80, 7960), "показ или сотые замера не те"


def test_the_alarm_repeats_until_delivered_and_stops_once_armed(tmp_path):
    """Тревога сказана по доставке: до неё слово повторяется, после взвода — тишина."""
    st = _stand(tmp_path, _make.loads(*[95] * 5),
                **{"resource_alerts.thresholds_percent.cpu": 100, "resource_alerts.thresholds_percent.disk": 100})
    _ticks(st, 3)
    assert st.events.kinds() == [(HIGH, "ram"), (HIGH, "ram")], "невзведённая тревога не повторилась"
    _make.ack(st, "health.resource_armed", HIGH, "ram", {"value": 95, "threshold": 80})
    st.events.clear()
    _ticks(st, 2)
    assert st.events.kinds() == [], "взведённая доставкой тревога повторилась"


def test_recovery_comes_after_the_streak_of_norm_and_only_after_an_alarm(tmp_path):
    readings = _make.loads(95, 95, 10, 10, 10, 10)
    st = _stand(tmp_path, readings, streak=1,
                **{"resource_alerts.thresholds_percent.cpu": 100, "resource_alerts.thresholds_percent.disk": 100})
    _ticks(st, 2)
    _make.ack(st, "health.resource_armed", HIGH, "ram", {"value": 95, "threshold": 80})
    st.events.clear()
    st.tick(TICK)
    assert st.events.kinds() == [(OK, "ram")], "отбой не пришёл или пришёл не по тому ресурсу"
    _make.ack(st, "health.resource_disarmed", OK, "ram", {"value": 10, "threshold": 80})
    st.events.clear()
    _ticks(st, 2)
    assert st.events.kinds() == [], "отбой повторился после доставки"


def test_a_norm_without_an_alarm_says_nothing(tmp_path):
    st = _stand(tmp_path, _make.loads(*[10] * 4))
    _ticks(st, 4)
    assert st.events.kinds() == [], "отбой без тревоги"


def test_the_switch_off_silences_the_alarms(tmp_path):
    st = _stand(tmp_path, _make.loads(*[95] * 3), **{"resource_alerts.enabled": False})
    _ticks(st, 3)
    assert st.events.kinds() == [], "тревога при выключенных тревогах ресурсов"


def test_a_field_not_read_moves_no_series_of_its_resource(tmp_path):
    """Память не прочитана — серия памяти стоит: «не узнать» не становится ни превышением, ни нормой."""
    unread = [_make.metrics(cpu=(k * 100, (k + 1) * 10_000), ram=None, data=(1000, 10)) for k in range(4)]
    st = _stand(tmp_path, unread)
    _ticks(st, 4)
    assert st.events.kinds() == [], "непрочитанное поле дало тревогу"
    got = st.api.resources()
    assert got is not None and got.ram is None and got.ram_total is None, "непрочитанная память показана числом"


def test_a_silent_host_service_is_no_reading_and_no_failure_of_the_tick(tmp_path):
    host = FakeHost()
    host.refuse("host.metrics", "unavailable", why="absent")
    st = _make.health_stand(tmp_path, host=host, settings={"app.monitoring.alert_streak": 1})
    _ticks(st, 3)
    assert st.events.kinds() == [], "молчание службы хоста стало тревогой"
    assert st.api.resources() is None, "замер выдуман без ответа службы хоста"


def test_the_threshold_and_the_streak_are_read_on_every_tick(tmp_path):
    st = _stand(tmp_path, _make.loads(*[85] * 4), streak=1,
                **{"resource_alerts.thresholds_percent.cpu": 100, "resource_alerts.thresholds_percent.disk": 100,
                   "resource_alerts.thresholds_percent.ram": 90})
    _ticks(st, 2)
    assert st.events.kinds() == []
    st.conf.change("resource_alerts.thresholds_percent.ram", 80)
    st.tick(TICK)
    assert st.events.kinds() == [(HIGH, "ram")], "новый порог не действует до перезапуска"


@pytest.mark.parametrize("name", ["health.resource_armed", "health.resource_disarmed"])
def test_both_after_delivery_actions_are_eager(tmp_path, name):
    """У шлюза с неработающим ботом подтверждать некому: действие исполняется при выпуске, иначе тревога шла бы письмом
    каждым тактом."""
    st = _make.health_stand(tmp_path)
    assert name in st.built.acks, "действие после доставки не объявлено ядру"
    assert st.built.acks[name].eager is True, "действие после доставки ждёт доставки и у установки без канала"


def test_the_gateway_alarm_is_its_own_record_with_the_value(tmp_path):
    st = _stand(tmp_path, _make.loads(*[93] * 2), role="gateway",
                **{"resource_alerts.thresholds_percent.cpu": 100, "resource_alerts.thresholds_percent.disk": 100})
    _ticks(st, 2)
    assert st.events.kinds() == [(GW_HIGH, "ram")], "у шлюза тревога не своей записью"
    assert st.events.of(GW_HIGH)[0].fields == {"value": 93}


def test_the_gateway_recovery_comes_after_the_alarm_was_armed(tmp_path):
    readings = _make.loads(93, 93, 5)
    st = _stand(tmp_path, readings, role="gateway",
                **{"resource_alerts.thresholds_percent.cpu": 100, "resource_alerts.thresholds_percent.disk": 100})
    _ticks(st, 2)
    _make.ack(st, "health.resource_armed", GW_HIGH, "ram", {"value": 93})
    st.events.clear()
    st.tick(TICK)
    assert st.events.kinds() == [(GW_OK, "ram")], "отбой шлюза не своей записью"
