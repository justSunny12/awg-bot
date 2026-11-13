"""Образцы модуля reserve: пара не собрана, гостевой зоны нет, отказов нет; не ограждён, пульта нет;
приглашения нет, приём аварийного кода закрыт."""
from __future__ import annotations

from awgbot.agent.reserve import model as m
from awgbot.agent.reserve.guest import model as gm
from tests.fakeagent import fill

SAMPLES = {
    "after_gateway_change": None,
    "after_version": None,
    "away_guard": fill(m.AwayVerdict),
    "card": None,
    "code_prompt": fill(m.CodePrompt),
    "emergency": fill(m.Emergency),
    "fenced": False,
    "gw_sections": fill(m.GwSections),
    "gw_snapshot_in": None,
    "guest_state": fill(gm.GuestState),
    "hosting": False,
    "main_status": None,
    "pair_alive": False,
    "pairing": fill(m.Pairing, wait="gone"),
    "peer_admin": fill(m.PeerAdmin),
    "peer_admin_opened": None,
    "pult": False,
    "quorum_pause": None,
    "refusal": None,
    "self_admin": False,
    "spare": fill(m.Spare),
    "unpaired": fill(m.Section),
}
