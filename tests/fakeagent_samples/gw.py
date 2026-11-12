"""Образцы модуля gw (шлюз): линк поднят, вопросов канала нет, обвязка в порядке."""
from __future__ import annotations

from awgbot.agent.gw import model as m
from tests.fakeagent import MOMENT, fill

SAMPLES = {
    "answer": fill(m.Answer, state="ok", section="admin", accepted=False),
    "health": m.Health(link_up=True, handshake_age_s=30, egress_ok=True, checks=[], at=MOMENT),
    "questions": [],
    "repair": m.Repaired(ok=True),
}
