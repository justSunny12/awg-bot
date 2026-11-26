"""cand_build.py — сборка сторон кандидата кворума у сервера: кандидат линии второй стороны (автомат `quorum_cand`:
ключи её линии, читатель фактов, держатель машины, сторона, исполнение открытия, хозяин гостя) и кандидат своей линии
в отъезде (автомат `quorum_back`).

Зовётся общей сборкой кворума (`build.build`) после сторон лидера и сокетов, до `engine.start()`: оба автомата у
движка называет она — каждый один раз. Ей же принадлежит то, что стороны лидера и сокетов узнают о кандидате после
своей сборки: двери оборота долгой задачи (`Sockets.cand_by`, `Sockets.qback_by` — сроки сторон укорачивают ожидание
оборота) и отметка удержания пробе своего голосующего (`OwnVoters.hold_by` — её ставит держатель машины кандидата).

Свой взгляд на её бот — одно суждение (`OwnEye`) читателю фактов, стороне и исполнению открытия: память о слепоте у
них общая. Потоков и тактов сборка не открывает.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.quorum.api import Spread
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum import cand_table, qback_table
from awgbot.agent.reserve.quorum.cand_blind import OwnEye
from awgbot.agent.reserve.quorum.cand_exec import CandExec
from awgbot.agent.reserve.quorum.cand_facts import CandReader
from awgbot.agent.reserve.quorum.cand_hold import CandHold
from awgbot.agent.reserve.quorum.cand_host import CandHost
from awgbot.agent.reserve.quorum.cand_keys import PeerKeysSide
from awgbot.agent.reserve.quorum.cand_machine import CandMachine
from awgbot.agent.reserve.quorum.cand_needs import AdminOpened, GuestWord, PkgRead
from awgbot.agent.reserve.quorum.cand_side import CandSide
from awgbot.agent.reserve.quorum.lead_facts import side_of
from awgbot.agent.reserve.quorum.lead_needs import ServerName
from awgbot.agent.reserve.quorum.lead_side import LeadSide
from awgbot.agent.reserve.quorum.own_gw import SlotsGw
from awgbot.agent.reserve.quorum.qback_facts import QBackReader
from awgbot.agent.reserve.quorum.qback_machine import QBackMachine
from awgbot.agent.reserve.quorum.qback_side import QBackSide
from awgbot.agent.reserve.quorum.sock_build import Socks
from awgbot.agent.reserve.session.api import GuestLink, Session
from awgbot.agent.reserve.take.api import Take
from awgbot.agent.slots import api as slots_api


@dataclass(frozen=True)
class CandSides:
    """Стороны кандидата — общей сборке кворума; читатель и держатель машины кандидата её линии — карточке."""
    cand: CandSide
    pkeys: PeerKeysSide
    host: CandHost
    qback: QBackSide
    reader: CandReader
    hold: CandHold
    eye: OwnEye


def build_cand(engine: Engine, kernel: Kernel, state: State, take: Take, session: Session, guestlink: GuestLink,
               guest: GuestWord, store: PairStore, slots: slots_api.Api, settings: Conf, clock: Clock,
               mono: Callable[[], float], spread: Spread, *, lead: LeadSide, socks: Socks, name: ServerName,
               pkg: PkgRead, admin_open: AdminOpened) -> CandSides:
    voters = socks.voters
    # кандидат линии второй стороны
    pkeys = PeerKeysSide(kernel, state, session, store, clock)
    eye = OwnEye(voters.seen, mono)
    machine = CandMachine(spread)
    reader = CandReader(engine, session, store, take, settings, name=name, eye=eye, mem=machine.hold, pkeys=pkeys,
                        pkg=pkg, admin_open=admin_open)
    engine.register(cand_table.spec(reader, clock), view=cand_table.view)
    cand = CandSide(engine, kernel, session, guestlink, clock, mono, reader, machine, eye, voters,
                    CandExec(engine, kernel, take, pkeys, pkg, eye))
    host = CandHost(kernel, reader, guest)
    # кандидат своей линии в отъезде: своё слово о линии говорит сторона лидера, шлюзы — свои
    qmachine = QBackMachine(spread)
    qreader = QBackReader(engine, partial(side_of, store), own=voters.seen, mem=qmachine.hold)
    engine.register(qback_table.spec(qreader, clock), view=qback_table.view)
    qback = QBackSide(engine, kernel, clock, mono, qreader, qmachine, lead, SlotsGw(slots), voters.seen, voters)
    socks.task.cand_by(cand)
    socks.task.qback_by(qback)
    voters.hold_by(machine.hold.hold_mark)
    return CandSides(cand=cand, pkeys=pkeys, host=host, qback=qback, reader=reader, hold=machine.hold,
                     eye=eye)


__all__ = ["CandSides", "build_cand"]
