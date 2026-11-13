"""Образцы модуля gw (шлюз): линк поднят, вопросов канала нет, обвязка в порядке; снимок панели
без разделов, SSH-доступ без фильтра, своих доменов нет, канал на связи, команды обновления нет."""
from __future__ import annotations

from awgbot.agent.gw import model as m
from awgbot.proto.types import Port
from tests.fakeagent import MOMENT, fill

SAMPLES = {
    "answer": fill(m.Answer, state="ok", section="admin", accepted=False),
    "health": m.Health(link_up=True, handshake_age_s=30, egress_ok=True, checks=[], at=MOMENT),
    "questions": [],
    "repair": m.Repaired(ok=True),
    "question_drop_stale": False,
    "admin_mark": False,
    "status": fill(m.Status, link_up=True, handshake_age_ms=30_000, hostname="gw1", server_name="Alpha",
                   mark_status="confirmed", ts=MOMENT),
    "ssh_screen": fill(m.SshScreen, port=22, ports=[22], new_plumbing=True),
    "ssh_allow": [],
    "ssh_port_busy": "",
    "ssh_port_change": Port(22),
    "ssh_allow_add": [],
    "ssh_allow_remove": [],
    "ssh_filter_put": None,
    "lan": [],
    "router": m.Router(net="192.0.2.0/24", addr="192.0.2.10"),
    "own": fill(m.OwnState, active=False, state="off"),
    "link": fill(m.Link, server_bot={"username": "srvbot"}),
    "channel": m.Channel(online=True, role="active"),
    "upd_panel": m.UpdPanel(state=""),
    "lan_domains": m.LanResult(ok=True, out=""),
    "own_sync": "",
    "restart_awg": m.Done(ok=True, detail="поднят"),
}
