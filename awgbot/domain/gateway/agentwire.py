"""agentwire.py — сборка агента шлюза над базой прежнего слоя и его порты.

Агент шлюза (`awgbot.agent.gwserver.GwAgent`) собирается при первом обращении
`GatewayServices.agent`, один раз на экземпляр. Часы — те же, что у прежнего слоя:
помощник времени берётся при каждом обращении, подмена `timeutil.now` действует и
на модули агента. Порты модулей шлюза над прежними методами — по мере переноса.
Отправка серверу сразу после ответа с терминала шлюза — клиентом канала процесса
(`runtime/gwrelay`).
"""
from __future__ import annotations

from awgbot.agent.gwserver import GwAgent
from awgbot.agent.kernel.clock import Clock
from awgbot.domain.services.agentwire import actor
from awgbot.util import timeutil


def build(services) -> GwAgent:
    """Агент шлюза над базой `services`."""
    clock = Clock(now=lambda: timeutil.now(),
                  add_period=lambda at, kind, extra: timeutil.add_period(at, kind, extra_seconds=extra))
    from awgbot.domain.gateway import (agentmods, agentports_host, agentports_lan, agentports_mon,
                                       agentports_own, agentports_reserve, agentports_ssh, agentports_svc)
    from awgbot.domain.services import agentports_updates_self
    from awgbot.runtime import gwrelay
    return GwAgent(services.db._kernel, clock=clock, actor=actor, **agentmods.ports(services),
                   host=agentports_host.ports(services), mon=agentports_mon.ports(services),
                   lan=agentports_lan.ports(services), own=agentports_own.ports(services),
                   svc=agentports_svc.ports(services), ssh=agentports_ssh.ports(services),
                   relay=gwrelay.Relay(services), reserve=agentports_reserve.ports(services),
                   updates_self=agentports_updates_self.ports(services),
                   mailbox=services.email_configured)
