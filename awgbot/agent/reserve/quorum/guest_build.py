"""guest_build.py — сборка лидера кворума гостевого экземпляра: автомат `quorum_lead` в базе гостя и его сторона.

Таблица и правила — те же, что у сервера (`lead_table`); свои у гостя — сборщик фактов и сторона над машиной клона.
Эпоха и роль журнала приходят проекцией `JrnView`: хранилище журнала сборке не нужно. Потоков сборка не открывает,
шаг старта движка зовёт общая сборка гостя.
"""
from __future__ import annotations

from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.guest.ctl.api import HostSide
from awgbot.agent.reserve.quorum import lead_table
from awgbot.agent.reserve.quorum.guest_facts import GuestReader
from awgbot.agent.reserve.quorum.guest_side import GuestSide
from awgbot.agent.reserve.quorum.lead_machine import LeadMachine
from awgbot.agent.reserve.quorum.lead_needs import ServerName
from awgbot.agent.traffic import api as traffic_api


def build_guest_lead(engine: Engine, ctl: HostSide, clock: Clock, mono: Callable[[], float], *,
                     name: ServerName | None = None, peer_name: ServerName | None = None,
                     traffic: traffic_api.Api | None = None) -> GuestSide:
    reader = GuestReader(engine, name=name, peer_name=peer_name)
    engine.register(lead_table.spec(reader, clock), view=lead_table.view)
    return GuestSide(engine, ctl, clock, mono, reader, LeadMachine(clone=True), traffic=traffic)


__all__ = ["build_guest_lead"]
