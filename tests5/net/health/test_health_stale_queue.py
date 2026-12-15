"""Слово «устарело» на настоящей очереди ядра: ждущая тревога ресурса после края нормы в очереди больше не ждёт.

Цена ошибки: ключ нити, которым владелец снимает, разошёлся с ключом, которым очередь выпустила, — снятие пустое,
а тревога, которой уже нет, приходит человеку.
"""
from __future__ import annotations

from awgbot.agent.health import build as health_build
from awgbot.agent.health import model as health_model
from awgbot.agent.health._host import core as health_host
from awgbot.agent.kernel.events import Queue
from awgbot.agent.kernel.wiring import Base
from awgbot.agent.roles import SERVER_ORDER
from tests5.kit import DictConf, FakeClock, FakeHost, ManualSched, kernel_db, module_def

from . import _make

TICK = "health.measure"
HIGH = "evt_health_resource_high"
SETTINGS = {"app.monitoring.alert_streak": 2, "resource_alerts.thresholds_percent.cpu": 100,
            "resource_alerts.thresholds_percent.disk": 100}


def test_a_waiting_alarm_is_gone_from_the_queue_after_the_norm_edge(tmp_path):
    host = FakeHost()
    for m in _make.loads(*[95] * 4, *[10] * 4):
        host.answer("host.metrics", m)
    clock = FakeClock()
    kernel = kernel_db(tmp_path / "agent.db", (module_def("notify.eventq"), module_def("health")))
    queue = Queue(kernel, clock=clock.clock, strict=True, owner="notify.eventq")
    queue.own_channel_by(lambda: True)     # канал есть: взводит только доставка
    sched = ManualSched("health", role="server", order=SERVER_ORDER)
    sched.monitor_s = _make.PERIOD_S
    base = Base(role="server", kernel=kernel, clock=clock.clock, events=queue.emitter_of("health"),
                conf=DictConf(tuple(health_model.SETTINGS), SETTINGS), timer=sched.timer(), actor=lambda: None,
                strict=True)
    built = health_build.build(base, host=health_host.Core(host), sleep=lambda s: None,
                               hostname=lambda: _make.HOSTNAME)
    for name, ack in built.acks.items():
        queue.on_ack(name, ack)
    sched.add_all(built.jobs)

    def alarms() -> list[str]:
        return [r.variant for r in queue.pending(("admin",)) if r.kind == HIGH]

    for _ in range(3):                                           # прогрев, затем две высоких
        sched.tick(TICK)
    assert alarms() == ["ram"], "тревога не ждёт в очереди"
    for _ in range(2):
        sched.tick(TICK)
    assert alarms() == [], "ждущая тревога осталась в очереди после края нормы"
    kernel.close()
