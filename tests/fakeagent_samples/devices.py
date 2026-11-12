"""Образцы модуля devices: одно устройство профиля пользователя."""
from __future__ import annotations

from awgbot.agent.devices import model as m
from awgbot.proto.types import Page, WgKey
from tests.fakeagent import MOMENT, blank, fill
from tests.fakeagent_samples import DEVICE, PROFILE
from tests.fakeagent_samples.identity import ISSUED

KEY = blank(WgKey)
PHONE = m.Device(id=DEVICE, profile=PROFILE, holder=None, name="Phone", address="192.0.2.11", iface="awg0", keyed=True,
                 gateway=False, blocked=[], routing=False, handover=False, twin_of=None, created_at=MOMENT)
REMOVED = m.Removed(device=DEVICE, name="Phone", profile=PROFILE, holder=None)

SAMPLES = {
    "add": PHONE,
    "claimed": None,
    "count": 1,
    "get": PHONE,
    "handover": ISSUED,
    "held": [],
    "list": Page(items=(PHONE,)),
    "lost": REMOVED,
    "mask_put": [],
    "move": fill(m.Moved, device=PHONE, recipient=m.Seat(profile=PROFILE, used=1, limit=3)),
    "owners": m.Owners(owner=PROFILE, holder=None),
    "quarantine": None,
    "rekey": PHONE,
    "remove": REMOVED,
    "rename": PHONE,
    "secret": fill(m.Secret, device=DEVICE, public_key=KEY, preshared_key=KEY, address="192.0.2.11", iface="awg0",
                   profile=PROFILE),
    "wire": [fill(m.Wire, device=DEVICE, profile=PROFILE, name="Phone", public_key=KEY, address="192.0.2.11",
                  iface="awg0")],
}
