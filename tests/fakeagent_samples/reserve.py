"""Образцы модуля reserve: пара не собрана, гостевой зоны нет, отказов нет; не ограждён, пульта нет;
приглашения нет, приём аварийного кода закрыт; действия раздела «🛟 Резерв» проходят; переезд, возврат
и рычаг возможны (причины отказа пусты), отметки ожидания правок нет, возврат записи гостю устарел,
гость вернуть пользователей не может."""
from __future__ import annotations

from awgbot.agent.reserve import model as m
from awgbot.agent.reserve.acts import model as a
from awgbot.agent.reserve.guest import model as gm
from awgbot.agent.reserve.move import model as mm
from awgbot.agent.reserve.views import model as v
from tests.fakeagent import fill

SAMPLES = {
    "accept_check": fill(a.AcceptInfo),
    "accept_go": fill(a.Accepting),
    "after_gateway_change": None,
    "after_version": None,
    "away_guard": fill(m.AwayVerdict),
    "c9_drop": False,
    "c9_wait": fill(mm.C9Screen, mark=None),
    "card": None,
    "code_mail": fill(a.CodeMailed),
    "code_prompt": fill(v.CodePrompt),
    "code_renew": fill(a.CodeShown),
    "code_show": fill(a.CodeShown),
    "code_shown": None,
    "dns": fill(v.DnsScreen),
    "dns_check": fill(a.DnsCheck),
    "dns_provider_next": None,
    "dns_token_put": None,
    "emergency": fill(v.Emergency),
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
    "invite": fill(a.Invited, invite=fill(a.InviteMsg)),
    "invite_cancel": fill(a.Cancelled, role="inviter", invite=fill(a.InviteMsg)),
    "invite_message_put": None,
    "main_status": None,
    "move": fill(mm.MoveLive),
    "move_ask": fill(mm.MoveAsk),
    "pair_alive": False,
    "pair_code": fill(a.PairCode, result="format"),
    "pairing": fill(v.Pairing, wait="gone"),
    "peer_admin": fill(v.PeerAdmin),
    "peer_admin_opened": None,
    "pult": False,
    "pult_give": None,
    "quorum_pause": None,
    "ready_put": fill(a.ReadyPut),
    "rearm": fill(mm.Rearmed),
    "rearm_ask": fill(mm.RearmAsk),
    "refusal": None,
    "return_ask": fill(mm.ReturnAsk),
    "return_put": None,
    "return_start": None,
    "rf_mine_put": None,
    "self_admin": False,
    "spare": fill(m.Spare),
    "toggles": fill(a.Toggles),
    "unpair": "",
    "unpaired": fill(v.Section),
}
