"""Образцы модуля health: сервер в порядке, нагрузка невысокая."""
from __future__ import annotations

from awgbot.agent.health import model as m
from tests.fakeagent import MOMENT

LOAD = m.Load(shown=12, centi=1200)
STATUS = m.HostStatus(ok=True, at=MOMENT, started_at=MOMENT, metrics=m.Metrics(cpu=LOAD, ram=LOAD, disk=LOAD),
                      metrics_at=MOMENT)

SAMPLES = {
    "observe": [],
    "refresh": STATUS,
    "resource_told": None,
    "resources": [],
    "restart_awg": None,
    "server_ok": True,
    "started_put": True,
    "status": STATUS,
}
