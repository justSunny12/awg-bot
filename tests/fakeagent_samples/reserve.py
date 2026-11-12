"""Образцы модуля reserve: пара не собрана, гостевой зоны нет, отказов нет."""
from __future__ import annotations

from awgbot.agent.reserve import model as m
from tests.fakeagent import fill

SAMPLES = {
    "after_gateway_change": None,
    "after_version": None,
    "away_guard": fill(m.AwayVerdict),
    "gw_sections": fill(m.GwSections),
    "gw_snapshot_in": None,
    "hosting": False,
    "main_status": None,
    "pair_alive": False,
    "quorum_pause": None,
    "refusal": None,
    "spare": fill(m.Spare),
}
