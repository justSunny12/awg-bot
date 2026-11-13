"""Образцы модуля traffic: месяц без лимита, немного трафика у профиля и его устройства."""
from __future__ import annotations

from awgbot.agent.traffic import model as m
from tests.fakeagent import MOMENT, fill
from tests.fakeagent_samples import DEVICE, PROFILE

GB = 1 << 30
FLOW = m.Flow(rx=2 * GB, tx=GB)
ZERO = m.Flow(rx=0, tx=0)
OF_DEVICE = fill(m.DeviceUsage, device=DEVICE, month=FLOW, period=FLOW, rf_month=ZERO)

SAMPLES = {
    "bonus": fill(m.Bonus, kind="off"),
    "bonus_parse": fill(m.Bonus, kind="gb", gb=10),
    "limit_device_put": m.LimitSet(limit=10 * GB, opened=False),
    "limit_profile_put": m.LimitSet(limit=50 * GB, opened=False),
    "limits_tick": m.LimitsReport(tell=[]),
    "month": m.Usage(profile=PROFILE, limit=0, bonus=0, bonus_granted=False, month=FLOW, period=FLOW, rf_month=ZERO),
    "month_reset": None,
    "month_total": m.Total(month=FLOW, rf_devices=ZERO, rf_server=ZERO),
    "months": [m.ProfileMonth(profile=PROFILE, month=FLOW, rf_month=ZERO)],
    "of_device": OF_DEVICE,
    "of_devices": [OF_DEVICE],
    "online": [m.Online(device=DEVICE, profile=PROFILE, last_handshake=MOMENT, online=True)],
    "owner_limit": 0,
    "period_reset": None,
    "poll": m.PollReport(online=1, first_seen=[]),
    "rf_by_profile": [],
    "rf_shown": m.RfShown(enabled=False, visible=False, error=""),
}
