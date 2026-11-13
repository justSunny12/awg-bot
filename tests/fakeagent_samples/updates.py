"""Образцы модуля updates: стоит последний выпуск, хода набора нет, отчётов не ждут."""
from __future__ import annotations

from awgbot.agent.updates import model as m
from tests.fakeagent import fill
from tests.fakeagent_samples import SLOT

TAG = "v5.0.0"
OUT = fill(m.FleetOut)

SAMPLES = {
    "after_restore": None,
    "alive": True,
    "apply": None,
    "available": "",
    "check": m.Checked(target=None, failed=False),
    "fleet_ack": OUT,
    "fleet_card": fill(m.FleetCard, row=fill(m.FleetGw, slot=SLOT, name="gw1", version=TAG, online=True), release=TAG),
    "fleet_delivered": None,
    "fleet_gw_retry": None,
    "fleet_gw_target": None,
    "fleet_hello": OUT,
    "fleet_message_put": None,
    "fleet_plan": fill(m.FleetPlan, release=TAG, tag=TAG, server=TAG, settled=True),
    "fleet_progress": None,
    "fleet_release": TAG,
    "fleet_retry": None,
    "fleet_running": False,
    "fleet_start": None,
    "fleet_tick": OUT,
    "mute": None,
    "on_start": fill(m.StartFacts, fleet=OUT),
    "prev_sweep": m.PrevSwept(dropped=False, version=""),
    "release_fetch": m.Fetched(path="/var/lib/awg-bot/release.tar.gz", sig=""),
    "release_plan": fill(m.ReleasePlan, tag=TAG, version=TAG, installed=TAG),
    "reports_pop": [],
    "reports_put": None,
    "restart": None,
    "restart_wait_pop": None,
    "restart_wait_put": None,
    "slot_drop": None,
    "state": fill(m.UpdatesState),
    "tick_check": fill(m.CheckFacts),
}
