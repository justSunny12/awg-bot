"""Образцы модуля blocks: ручная блокировка без уведомлений."""
from __future__ import annotations

from awgbot.agent.blocks import model as m

BLOCKED = m.Blocked(reasons=["admin_silent"], changed=True, tell=[])
UNBLOCKED = m.Blocked(reasons=[], changed=True, tell=[])

SAMPLES = {
    "device_block": BLOCKED,
    "device_follow": [],
    "device_inherit": [],
    "device_put": True,
    "device_unblock": UNBLOCKED,
    "profile_block": BLOCKED,
    "profile_put": True,
    "profile_unblock": UNBLOCKED,
}
