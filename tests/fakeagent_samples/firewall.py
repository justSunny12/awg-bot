"""Образцы модуля firewall: фильтр включён, пробы нет, пускает одну подсеть администратора."""
from __future__ import annotations

from awgbot.agent.firewall import model as m
from tests.fakeagent import MOMENT, fill

NET = "203.0.113.0/24"
BY = m.By(channel="chat", user="")
TRIAL = fill(m.Trial, id=1, allow=[NET], seconds=300, until=MOMENT, by=BY)
END = fill(m.TrialEnd, id=1, allow=[NET], by=BY, until=MOMENT)

SAMPLES = {
    "allow_add": fill(m.Added, entries=[NET]),
    "allow_remove": fill(m.Removed, allow=[]),
    "confirm": END,
    "disable": fill(m.Off),
    "due": None,
    "enable": None,
    "enabled": True,
    "last": None,
    "legacy_gate_retire": False,
    "open_ports_put": None,
    "preview": fill(m.Preview, allow4=[NET], filter=True, ssh_port=2222),
    "rollback": m.RolledBack(end=END, fresh=True),
    "state": fill(m.FwState, enabled=True, present=True, in_file=True, allow=[NET], allow4=[NET], ssh_port=2222),
    "sync": "ok",
    "tick": [],
    "told": True,
    "trial": None,
    "trial_attach": True,
    "trial_start": TRIAL,
}
