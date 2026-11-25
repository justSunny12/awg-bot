"""probe_build.py — сборка стороны зондов кворума сервера. Потоков и тактов не открывает: `tick`, `apply` и входы
слов зовёт общая сборка кворума."""
from __future__ import annotations

from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.peers import api as peers_api
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum.api import QuorumHost
from awgbot.agent.reserve.quorum.probe_addr import ProbeAddr
from awgbot.agent.reserve.quorum.probe_model import Addrs, LeadRead, OwnView
from awgbot.agent.reserve.quorum.probe_side import ProbeSide
from awgbot.agent.reserve.session.api import Session


def build_probes(kernel: Kernel, state: State, session: Session, store: PairStore, host: QuorumHost,
                 peers: peers_api.Api, clock: Clock, mono: Callable[[], float], *, lead: LeadRead, addrs: Addrs,
                 view: OwnView) -> ProbeSide:
    """`state` — таблица `st_reserve`; `lead` — сторона лидера своей линии, `addrs` — адреса серверов пары, `view` —
    взгляд своего голосующего по имени интерфейса зонда."""
    return ProbeSide(kernel, state, session, store, host, peers, clock, mono, lead=lead, addrs=addrs, view=view,
                     addr=ProbeAddr(fresh=session.you, mono=mono))


__all__ = ["build_probes"]
