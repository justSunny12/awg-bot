"""lead_build.py — сборка стороны лидера кворума у сервера: автомат `quorum_lead` в движке, сборщик фактов, машина
лидера в памяти. Потоков и тактов сборка не открывает: `tick`, `due`, `probe_in`, `word_in` зовёт общая сборка
кворума.
"""
from __future__ import annotations

from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum import lead_table
from awgbot.agent.reserve.quorum.lead_facts import Reader
from awgbot.agent.reserve.quorum.lead_machine import LeadMachine
from awgbot.agent.reserve.quorum.lead_needs import Overlaps, QKeysRead, ServerName
from awgbot.agent.reserve.quorum.lead_side import LeadSide
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.slots import api as slots_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.updates import api as updates_api


def build_lead(engine: Engine, kernel: Kernel, keys: Keys, session: Session, store: PairStore, slots: slots_api.Api,
               traffic: traffic_api.Api, updates: updates_api.Api, settings: Conf, clock: Clock,
               mono: Callable[[], float], *, qkeys: QKeysRead, overlaps: Overlaps, name: ServerName) -> LeadSide:
    reader = Reader(engine, keys, session, store, slots, updates, settings, qkeys=qkeys, overlaps=overlaps, name=name)
    engine.register(lead_table.spec(reader, clock), view=lead_table.view)
    return LeadSide(engine, kernel, session, traffic, clock, mono, reader, LeadMachine())


__all__ = ["build_lead"]
