"""Образцы модуля routing: доступ развёрнут и включён, профилю пользователя разрешён, на его
телефоне включён; трафик несёт слот шлюза, канал жив."""
from __future__ import annotations

from awgbot.agent.routing import model as m
from tests.fakeagent import fill
from tests.fakeagent_samples import DEVICE, PROFILE, SLOT

PHONE = m.Switch(device=DEVICE, name="Phone", on=True, keyed=True, owner=PROFILE, held=False)

SAMPLES = {
    "admin_shown": m.AdminShown(visible=True, ok=True, line=None),
    "counts": m.Counts(on=1, total=1),
    "device_put": None,
    "devices_put": 1,
    "domain_remove": True,
    "domains": [],
    "domains_add": fill(m.DomainsAdded, added=["example.org"], limit=100, routed_later=1),
    "domains_clear": 0,
    "grantable": [m.Grantable(profile=PROFILE, name="Vera", allowed=True)],
    "health": True,
    "lists_refresh": 41200,
    "panel": m.Panel(visible=True, devices=[PHONE], lent=[], on=1, total=1, domains=[], link_ok=True),
    "params": fill(m.Params, probe_seconds=30, window=10, need=5, availability=50, window_minutes=5,
                   standby_minutes=5, failover=True, interval_minutes=10, lists_every_hours=6),
    "profiles_put": [],
    "probe": m.Probe(verdict="ok", slot=SLOT, name="NASPi", virtual=False),
    "provision": "",
    "shown": m.Shown(visible=True, on=1, total=1, ok=True),
    "state": fill(m.RoutingState, provisioned=True, enabled=True, working=True, active=SLOT),
    "subject_put": 1,
    "switch": None,
}
