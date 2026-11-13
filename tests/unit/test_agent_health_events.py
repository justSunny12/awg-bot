"""Модуль здоровья сам выпускает свои слова событиями очереди — скачок живости,
простой дольше порога (со звуком или по правилам тихих часов), тревога и отбой
ресурса — тем же шагом, что ведёт отметку; перезапуск службы AWG по кнопке —
со сверкой метки старта и блокировок сразу после него.

Цена ошибки: такт, вызванный мимо прежней обёртки (провод), ведёт серии и
молчит — администратор не узнаёт о беде; сверка блокировок только по такту
монитора — после сорвавшегося подъёма заблокированные открыты до трёх минут;
сверка после отказа перезапуска — лишний вызов службы хоста над тем, что не
менялось.
"""
from __future__ import annotations

from typing import Callable

import pytest

from awgbot.agent.health.model import Metrics
from awgbot.agent.health.ops import Health, Ports, load
from awgbot.agent.kernel.events import Events
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from tests import eventkit
from tests.healthstand import Stand

pytestmark = pytest.mark.unit


def _m(cpu: float, ram: float = 10.0, disk: float = 95.0) -> Metrics:
    return Metrics(cpu=load(cpu), ram=load(ram), disk=load(disk))


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "h.db")
    yield s
    s.close()


@pytest.fixture
def q(st) -> Events:
    return Events(st.kernel, clock=st.clock, strict=True)


def _mod(st: Stand, q: Events, **extra: Callable[[], object]) -> Health:
    return Health(st.kernel, clock=st.clock, events=q,
                  ports=Ports(service=st.service, metrics=st.meter, conf=lambda: st.conf, **extra))


def test_a_jump_is_an_event_and_the_first_mark_is_not(st, q):
    h = _mod(st, q)
    h.observe(True)
    assert eventkit.queued(q) == [], "первая отметка — не скачок"
    h.observe(False)
    assert eventkit.said_names(q) == [ev.evt_interface_service_down]
    h.observe(True)                                    # отбой снимает ждущую тревогу — нить у очереди
    assert eventkit.said_names(q)[-1] == ev.evt_interface_service_up


@pytest.mark.parametrize("loud, variant, urgency", [(True, "loud", "critical"), (False, "calm", None)])
def test_a_long_downtime_is_one_event_with_its_minutes(st, q, loud, variant, urgency):
    st.set(down_loud=loud)
    h = _mod(st, q)
    h.observe(False)
    st.tick(6 * 60)
    h.observe(False)
    st.tick(60)
    h.observe(False)
    down = eventkit.queued(q, ev.evt_interface_service_stayed_down)
    assert [(e.variant, e.fields) for e in down] == [(variant, {"minutes": 5})], "простой — одно слово за эпизод"
    if urgency is not None:
        assert down[0].urgency == urgency


def test_the_downtime_called_alone_speaks_too(st, q):
    h = _mod(st, q)
    h.downtime(False)
    st.tick(6 * 60)
    assert h.downtime(False) is not None
    assert eventkit.said_names(q) == [f"{ev.evt_interface_service_stayed_down}.loud"]


def test_resource_alarm_and_recovery_name_the_resource(st, q):
    h = _mod(st, q)
    for _ in range(3):
        h.resources(_m(95.0))
    names = eventkit.said_names(q)
    assert names == [f"{ev.evt_health_resource_high}.cpu", f"{ev.evt_health_resource_high}.disk"], names
    assert eventkit.queued(q, ev.evt_health_resource_high, "cpu")[0].fields == {"value": 95, "threshold": 80,
                                                                                "streak": 3}
    for e in eventkit.queued(q, ev.evt_health_resource_high):
        h.resource_told(e.variant, "high")             # доставлено: тревога взведена
    for _ in range(3):
        h.resources(_m(10.0, disk=10.0))
    back = eventkit.queued(q, ev.evt_health_resource_recovered)
    assert [(e.variant, e.fields) for e in back] == [("cpu", {"value": 10, "threshold": 80}),
                                                    ("disk", {"value": 10, "threshold": 80})]


def test_a_restart_checks_the_start_mark_then_the_blocks(st, q):
    done: list[str] = []
    h = _mod(st, q, restarted=lambda: done.append("mark"), blocks=lambda: done.append("blocks"))
    h.restart_awg()
    assert st.service.restarts == 1 and done == ["mark", "blocks"]
    st.service.refuse = "DUMMY-refusal"
    with pytest.raises(ApiError):
        h.restart_awg()
    assert done == ["mark", "blocks"], "после отказа перезапуска сверять нечего"


def test_without_neighbours_a_restart_is_only_a_restart(st):
    st.health.restart_awg()
    assert st.service.restarts == 1
