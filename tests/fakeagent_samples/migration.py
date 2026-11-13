"""Образцы модуля migration: переезд не начат, один профиль с одним устройством."""
from __future__ import annotations

from awgbot.agent.migration import model as m
from tests.fakeagent import fill
from tests.fakeagent_samples import DEVICE, PROFILE

PROGRESS = m.Progress(profiles_done=0, profiles_total=1, devices_done=0, devices_total=1, complete=False)

SAMPLES = {
    "birth_twin": DEVICE + 1,
    "cancel": 0,
    "dedup_twins": 0,
    "finish": fill(m.Finished),
    "finish_preview": fill(m.FinishPreview),
    "greeting": None,
    "moved_devices": [],
    "orphan_names": [],
    "orphans": [],
    "overview": fill(m.Overview, rows=[m.ProfileRow(profile=PROFILE, moved=0, live=1)]),
    "pending": [],
    "prepare": fill(m.Prepared, interface="awg1", port=51821, subnet_prefix="198.51.100"),
    "profile_devices": [m.DeviceRow(device=DEVICE, moved=False, seen=0)],
    "profile_progress": m.ProfileProgress(moved=0, live=1, visible=1),
    "progress": PROGRESS,
    "promoted_pop": "",
    "restart_done": None,
    "start": fill(m.Started, started=True, devices=1, profiles=1),
    "start_preview": m.StartPreview(profiles=1, devices=1, create=1),
    "state": fill(m.MigrationState),
    "watch": fill(m.WatchFacts),
}
