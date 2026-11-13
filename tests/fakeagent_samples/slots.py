"""Образцы модуля slots: один слот на устройстве администратора, активный, канал не подключался."""
from __future__ import annotations

from awgbot.agent.slots import model as m
from awgbot.agent.slots.acts import model as acts
from awgbot.agent.slots.join import model as jm
from awgbot.agent.slots.views import model as views
from awgbot.proto.types import IfName, Moment, Net4, Port
from tests.fakeagent import fill
from tests.fakeagent_samples import DEVICE, SLOT

SLOT_ROW = m.Slot(id=SLOT, device=DEVICE, link_if=IfName("awglink"), link_port=Port(443),
                  link_cidr=Net4("198.51.100.0/30"), preferred=True, label="", lan_subnets=[], lan_mode=False,
                  created_at=Moment("2026-11-01T12:00:00+03:00"), online=False, link_ok=True, handshake_age=12, join=None)
ROW = fill(m.Row, gateway=SLOT_ROW, device=m.SlotDevice(id=DEVICE, name="NASPi", rx_month=0, tx_month=0),
           active=True, display="NASPi", rekey=fill(m.RekeyCard))
CARD = fill(m.Card, slot=SLOT, rows=[ROW], lan_space=fill(m.LanSpace))
REKEY = m.Rekey(stage="", since=None)

SAMPLES = {
    "bot": acts.BotState(token=True, off=False, no_bot=False, removable=True),
    "bot_off": False,
    "bot_put": acts.BotPut(new_bot=False, online=False),
    "by_device": SLOT,
    "card": CARD,
    "channel": fill(m.ChannelState),
    "drift": fill(m.Drift, name="NASPi"),
    "get": SLOT_ROW,
    "join": None,
    "join_bot_put": None,
    "join_cancel": None,
    "join_code": jm.JoinVerdict(result="ok", left=3),
    "join_command": "",
    "join_issue": fill(jm.Issued, slot=SLOT, join="0123456789abcdef", command="DUMMY",
                       expires_at=Moment("2026-11-01T13:00:00+03:00"),
                       rec=fill(jm.JoinRec, slot=SLOT, join="0123456789abcdef", kind="new", state="waiting",
                                expires="2026-11-01T13:00:00+03:00")),
    "join_message": None,
    "join_peek": SLOT,
    "join_wait": "gone",
    "candidates": [],
    "label": None,
    "lan_mode": None,
    "lan_nets": fill(acts.LanPut),
    "list": [SLOT_ROW],
    "old_uplink": [],
    "overview": views.Overview(rows=[ROW], joins=[]),
    "peer_nets": fill(m.PeerNets, state="few"),
    "peers": fill(m.Peers, off="few"),
    "prefer": None,
    "ping": 12,
    "rekey": acts.RekeyStarted(rekey=REKEY, sent=False),
    "rekey_cancel": None,
    "rekey_slots": [m.Named(slot=SLOT, name="NASPi")],
    "rekey_state": REKEY,
    "remove": acts.Removed(device=DEVICE, name="NASPi", active=False, token_var="", token_path=""),
    "resolver": None,
    "smb_tunnel": m.SmbTunnel(on=False, blocked=""),
    "smb_tunnel_put": True,
    "token_slots": [m.Named(slot=SLOT, name="NASPi")],
}
