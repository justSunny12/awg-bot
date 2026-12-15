"""Свежесть замера ресурсов (`Resources.fresh`) и модуль AWG администратору.

Цена ошибки: экран показывает замер, снятый до того, как такт встал, как сегодняшний (администратор верит цифрам
часовой давности); порог устаревания придумывает показывающий, и он расходится с правилом монитора шлюза;
«замера нет» подменяется несвежим пустым замером.
"""
from __future__ import annotations

from awgbot.agent.health import calc
from awgbot.agent.health.model import FRESH_TICKS, fresh_age
from tests5.kit import FakeHost

from . import _make


def _measured(tmp_path):
    host = FakeHost()
    for m in _make.loads(10, 10, 20, 20):
        host.answer("host.metrics", m)
    st = _make.health_stand(tmp_path, host=host)
    return st


def test_no_measure_is_none_not_a_stale_reading(tmp_path):
    st = _make.health_stand(tmp_path)
    assert st.api.resources() is None, "«замера нет» стало несвежим замером"


def test_a_fresh_measure_is_fresh_and_the_answer_of_measure_too(tmp_path):
    st = _measured(tmp_path)
    assert st.api.measure().fresh is True, "только что снятый замер назван устаревшим"
    assert st.api.resources().fresh is True


def test_a_measure_older_than_two_ticks_is_stale_and_keeps_its_values(tmp_path):
    st = _measured(tmp_path)
    taken = st.api.measure()
    st.clock.shift(seconds=FRESH_TICKS * _make.PERIOD_S)
    assert st.api.resources().fresh is True, "замер ровно двух тактов уже назван устаревшим"
    st.clock.shift(seconds=1)
    got = st.api.resources()
    assert got is not None and got.fresh is False, "замер старше двух тактов назван свежим"
    assert (got.cpu, got.ram, got.at) == (taken.cpu, taken.ram, taken.at), "устаревший замер потерял значения"


def test_a_tick_makes_the_reading_fresh_again(tmp_path):
    st = _measured(tmp_path)
    st.api.measure()
    st.clock.shift(seconds=3 * _make.PERIOD_S)
    assert st.api.resources().fresh is False
    st.tick("health.measure")
    assert st.api.resources().fresh is True, "замер такта не освежил ресурсы"


def test_the_period_is_read_at_every_answer(tmp_path):
    """Период такта меняют настройкой без перезапуска: порог свежести идёт за ним."""
    host = FakeHost()
    for m in _make.loads(10, 10):
        host.answer("host.metrics", m)
    st = _make.health_stand(tmp_path, host=host)
    from awgbot.agent.health import build as health_build
    from awgbot.agent.health._host import core as health_host
    own = health_build.build(st.base, host=health_host.Core(host),
                             sleep=lambda s: None, hostname=lambda: _make.HOSTNAME)
    api = own[0].api if isinstance(own, tuple) else own.api
    api.measure()
    st.clock.shift(seconds=FRESH_TICKS * _make.PERIOD_S + 1)
    assert api.resources().fresh is False
    st.sched.monitor_s = 10 * _make.PERIOD_S
    assert api.resources().fresh is True, "порог свежести не пошёл за периодом такта"


def test_the_record_does_not_carry_freshness():
    """Свежесть считает читающий по возрасту: запись без неё, разобранная запись — несвежая до сверки."""
    st_at = "2026-11-01T15:00:00+03:00"
    raw = calc.encode(calc.decode('{"at": "%s"}' % st_at))         # type: ignore[arg-type]
    assert "fresh" not in raw
    assert calc.decode(raw).fresh is False                          # type: ignore[union-attr]


def test_the_rule_is_two_ticks_and_an_unknown_age_is_stale():
    assert fresh_age(0, 60) and fresh_age(120, 60), "замер в пределах двух тактов не свежий"
    assert not fresh_age(121, 60), "замер старше двух тактов свежий"
    assert not fresh_age(None, 60), "возраст не узнать — а замер назван свежим"
    assert not fresh_age(-1, 60), "замер позже часов назван свежим"
