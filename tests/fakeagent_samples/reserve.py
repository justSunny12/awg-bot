"""Образцы модуля reserve: пара не собрана, гостевой зоны нет, отказов нет; не ограждён, пульта нет;
приглашения нет, приём аварийного кода закрыт; переезд, возврат и рычаг возможны (причины отказа
пусты), отметки ожидания правок нет, возврат записи гостю устарел, гость вернуть пользователей не
может."""
from __future__ import annotations

from awgbot.agent.reserve import model as m
from awgbot.agent.reserve.guest import model as gm
from awgbot.agent.reserve.move import model as mm
from tests.fakeagent import fill

SAMPLES = {
    "after_gateway_change": None,
    "after_version": None,
    "away_guard": fill(m.AwayVerdict),
    "c9_drop": False,
    "c9_wait": fill(mm.C9Screen, mark=None),
    "card": None,
    "code_prompt": fill(m.CodePrompt),
    "emergency": fill(m.Emergency),
    "evict": None,
    "evict_ask": fill(mm.EvictAsk),
    "force": None,
    "force_ask": fill(mm.ForceAsk),
    "fenced": False,
    "guest_back": None,
    "guest_card": fill(mm.GuestCard, quorum=None),
    "gw_sections": fill(m.GwSections),
    "gw_snapshot_in": None,
    "guest_state": fill(gm.GuestState),
    "hosting": False,
    "main_status": None,
    "move": fill(mm.MoveLive),
    "move_ask": fill(mm.MoveAsk),
    "pair_alive": False,
    "pairing": fill(m.Pairing, wait="gone"),
    "peer_admin": fill(m.PeerAdmin),
    "peer_admin_opened": None,
    "pult": False,
    "pult_give": None,
    "quorum_pause": None,
    "rearm": fill(mm.Rearmed),
    "rearm_ask": fill(mm.RearmAsk),
    "refusal": None,
    "return_ask": fill(mm.ReturnAsk),
    "return_start": None,
    "self_admin": False,
    "spare": fill(m.Spare),
    "unpaired": fill(m.Section),
}
