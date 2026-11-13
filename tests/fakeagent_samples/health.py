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
    "shown": m.Shown(ok=True, started_at=MOMENT, metrics=m.Metrics(cpu=LOAD, ram=LOAD, disk=LOAD), ram_used_mb=512,
                     ram_total_mb=4096, disks=[m.Disk(used=105, total=2000)], metrics_at=MOMENT),
    "started_put": True,
    "status": STATUS,
}
