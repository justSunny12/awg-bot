"""sock_build.py — сборка сокетов кворума стороны сервера: ответчик, свои голосующие и оборот долгой задачи над ними.

Потоков сборка не открывает: `task.run` берёт долгая задача, `voters.probe_tick` — такт зондов (желаемые интерфейсы
ему отдаёт сторона зондов), `voters.view` — шов взгляда своего голосующего стороне зондов.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.peers import api as peers_api
from awgbot.agent.quorum.api import Spread
from awgbot.agent.reserve.quorum import dgram
from awgbot.agent.reserve.quorum.api import Dgram, QuorumHost
from awgbot.agent.reserve.quorum.own_voter import OwnVoters
from awgbot.agent.reserve.quorum.responder import Responder
from awgbot.agent.reserve.quorum.sock_model import IfIndex, LeadPort
from awgbot.agent.reserve.quorum.sockets import Sockets
from awgbot.agent.reserve.session.api import Session


@dataclass(frozen=True)
class Socks:
    task: Sockets
    voters: OwnVoters


def build_socks(host: QuorumHost, peers: peers_api.Api, session: Session, clock: Clock, mono: Callable[[], float],
                spread: Spread, net: Callable[[], Dgram], *, lead: LeadPort,
                ifindex: IfIndex = dgram.ifindex) -> Socks:
    """`net` — новый объект шва датаграмм на каждый сокет: ответчику и каждому своему зонду."""
    voters = OwnVoters(lead, host, session, clock, mono, spread, net)
    responder = Responder(lead, host, peers, net, mono, ifindex)
    return Socks(Sockets(lead, responder, voters), voters)


__all__ = ["Socks", "build_socks"]
